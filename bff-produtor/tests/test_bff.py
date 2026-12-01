import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.main import app
from app import proxy


class BffProdutorTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.headers = {
            "X-Authenticated-Role": "produtor",
            "X-Authenticated-Producer": "produtor-autorizado",
            "X-Correlation-Id": "00000099-0000-4000-8000-000000000001",
            "Authorization": "Bearer token",
            "Idempotency-Key": "00000099-0000-4000-8000-000000000002",
        }

    def test_coletor_retorna_falha_none_em_resposta_valida(self):
        request = Request({
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/v1/editais",
            "raw_path": b"/api/v1/editais",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 1),
            "server": ("127.0.0.1", 8000),
        })
        request.state.correlation_id = self.headers["X-Correlation-Id"]
        upstream = httpx.Response(
            200,
            json={"items": [{"id": "edital-1"}], "paginacao": {"totalPaginas": 1}},
        )
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream):
            itens, falha = asyncio.run(
                proxy.coletar_paginas("editais", "editais", request, {"status": "PUBLICADO"})
            )

        self.assertEqual(itens, [{"id": "edital-1"}])
        self.assertIsNone(falha)

    def test_assistente_recebe_produtor_id_do_token(self):
        upstream = httpx.Response(200, json={"resposta": "Consulte o edital."})
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream) as chamada:
            response = self.client.post(
                "/api/v1/assistente/perguntas",
                headers=self.headers,
                json={"pergunta": "Como participo?", "produtorId": "produtor-informado"},
            )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(chamada.await_args.kwargs["corpo"])
        self.assertEqual(payload["produtorId"], "produtor-autorizado")
        self.assertNotEqual(payload["produtorId"], "produtor-informado")
        forwarded_headers = proxy.cabecalhos_requisicao(chamada.await_args.args[2])
        self.assertEqual(
            forwarded_headers["X-Correlation-Id"],
            self.headers["X-Correlation-Id"],
        )
        self.assertEqual(
            forwarded_headers["idempotency-key"],
            self.headers["Idempotency-Key"],
        )

    def test_lista_de_editais_exclui_rascunhos(self):
        publicados = [{"id": "edital-publicado", "status": "PUBLICADO", "itens": []}]
        encerrados = [{"id": "edital-encerrado", "status": "ENCERRADO", "itens": []}]
        with patch(
            "app.proxy.coletar_paginas",
            new_callable=AsyncMock,
            side_effect=[(publicados, None), (encerrados, None)],
        ) as coletar:
            response = self.client.get("/api/v1/editais", headers=self.headers)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {item["status"] for item in response.json()["items"]},
            {"PUBLICADO", "ENCERRADO"},
        )
        self.assertEqual(coletar.await_count, 2)

    def test_produtor_nao_consulta_edital_rascunho(self):
        upstream = httpx.Response(
            200,
            json={"id": "edital-rascunho", "status": "RASCUNHO", "itens": []},
        )
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream):
            response = self.client.get("/api/v1/editais/edital-rascunho", headers=self.headers)

        self.assertEqual(response.status_code, 404)

    def test_produtor_nao_consulta_proposta_de_terceiro(self):
        upstream = httpx.Response(
            200,
            json={"id": "proposta-1", "produtorId": "outro-produtor"},
        )
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream):
            response = self.client.get("/api/v1/propostas/proposta-1", headers=self.headers)

        self.assertEqual(response.status_code, 404)

    def test_consulta_de_reserva_de_outro_produtor_retorna_404(self):
        reserva = httpx.Response(200, json={"id": "reserva-1", "ofertaId": "oferta-1"})
        oferta = httpx.Response(200, json={"id": "oferta-1", "produtorId": "outro-produtor"})
        with patch("app.proxy.chamada", new_callable=AsyncMock, side_effect=[reserva, oferta]):
            response = self.client.get("/api/v1/reservas/reserva-1", headers=self.headers)

        self.assertEqual(response.status_code, 404)

    def test_criacao_de_oferta_sobrescreve_produtor_do_corpo(self):
        upstream = httpx.Response(
            201,
            json={
                "id": "oferta-1",
                "produtorId": "produtor-autorizado",
                "_links": {"self": {"href": "/api/v1/ofertas/oferta-1"}},
            },
            headers={"Location": "/api/v1/ofertas/oferta-1"},
        )
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream) as chamada:
            response = self.client.post(
                "/api/v1/ofertas",
                headers=self.headers,
                json={
                    "produtorId": "produtor-informado",
                    "produto": "Arroz",
                    "quantidadeDisponivel": {"valor": "20.00", "unidade": "kg"},
                },
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.headers["location"], "/produtor/api/v1/ofertas/oferta-1")
        self.assertEqual(
            response.json()["_links"]["self"]["href"],
            "/produtor/api/v1/ofertas/oferta-1",
        )
        payload = json.loads(chamada.await_args.kwargs["corpo"])
        self.assertEqual(payload["produtorId"], "produtor-autorizado")


if __name__ == "__main__":
    unittest.main()
