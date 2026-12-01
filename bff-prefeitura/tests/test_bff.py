import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.main import app
from app import proxy


class BffPrefeituraTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.headers = {
            "X-Authenticated-Role": "gestor",
            "X-Authenticated-Institution": "prefeitura-autorizada",
            "X-Correlation-Id": "00000099-0000-4000-8000-000000000001",
            "Authorization": "Bearer token",
        }

    def test_coletor_retorna_falha_none_em_resposta_valida(self):
        request = Request({
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/v1/escolas",
            "raw_path": b"/api/v1/escolas",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 1),
            "server": ("127.0.0.1", 8000),
        })
        request.state.correlation_id = self.headers["X-Correlation-Id"]
        upstream = httpx.Response(
            200,
            json={"items": [{"id": "escola-1"}], "paginacao": {"totalPaginas": 1}},
        )
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream):
            itens, falha = asyncio.run(
                proxy.coletar_paginas("editais", "escolas", request, {})
            )

        self.assertEqual(itens, [{"id": "escola-1"}])
        self.assertIsNone(falha)

    def test_lista_de_escolas_usa_a_instituicao_do_token(self):
        upstream = httpx.Response(200, json={"items": []})
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream) as chamada:
            response = self.client.get(
                "/api/v1/escolas?prefeituraId=outra-prefeitura",
                headers=self.headers,
            )

        self.assertEqual(response.status_code, 200)
        parametros = chamada.await_args.kwargs["parametros"]
        self.assertIn(("prefeituraId", "prefeitura-autorizada"), parametros)
        self.assertNotIn(("prefeituraId", "outra-prefeitura"), parametros)

    def test_metricas_do_assistente_sao_repassadas_com_correlacao(self):
        upstream = httpx.Response(200, json={"perguntas": 4})
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream) as chamada:
            response = self.client.get("/api/v1/assistente/metricas", headers=self.headers)

        self.assertEqual(response.json(), {"perguntas": 4})
        self.assertEqual(chamada.await_args.args[:2], ("assistente", "metricas"))
        self.assertEqual(
            proxy.cabecalhos_requisicao(chamada.await_args.args[2])["X-Correlation-Id"],
            self.headers["X-Correlation-Id"],
        )

    def test_assistente_sem_configuracao_retorna_indisponibilidade_explicita(self):
        with patch.dict(proxy.SERVICOS, {"assistente": ""}):
            response = self.client.get("/api/v1/assistente/metricas", headers=self.headers)

        self.assertEqual(response.status_code, 501)
        self.assertEqual(
            response.json()["detail"],
            "Serviço assistente não configurado nesta composição.",
        )

    def test_dashboard_do_gestor_agrega_editais_e_saude_dos_servicos(self):
        upstream = httpx.Response(
            200,
            json={
                "items": [{"id": "edital-1"}],
                "paginacao": {"total": 1},
            },
        )
        with patch(
            "app.proxy.chamada",
            new_callable=AsyncMock,
            return_value=upstream,
        ) as chamada, patch(
            "app.main.consulta_health",
            new_callable=AsyncMock,
            side_effect=[{"status": "ok"}, {"status": "ok"}],
        ):
            response = self.client.get("/api/v1/dashboard", headers=self.headers)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["dashboard"]["editaisPublicados"], 1)
        self.assertEqual(response.json()["dashboard"]["itens"], [{"id": "edital-1"}])
        self.assertEqual(
            chamada.await_args.kwargs["parametros"],
            [("status", "PUBLICADO"), ("prefeituraId", "prefeitura-autorizada")],
        )

    def test_dashboard_da_escola_mostra_somente_editais_da_propria_escola(self):
        escola_id = "escola-autorizada"
        editais = [{
            "id": "edital-proprio",
            "status": "PUBLICADO",
            "itens": [{"id": "item-proprio", "escolaId": escola_id}],
        }, {
            "id": "edital-alheio",
            "status": "PUBLICADO",
            "itens": [{"id": "item-alheio", "escolaId": "outra-escola"}],
        }]
        with patch(
            "app.proxy.coletar_paginas",
            new_callable=AsyncMock,
            return_value=(editais, None),
        ) as coletar, patch(
            "app.main.consulta_health",
            new_callable=AsyncMock,
            return_value={"status": "ok"},
        ):
            response = self.client.get(
                "/api/v1/dashboard",
                headers={**self.headers, "X-Authenticated-Role": "escola",
                         "X-Authenticated-Institution": escola_id},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["dashboard"]["editaisPublicados"], 1)
        self.assertEqual(
            response.json()["dashboard"]["itens"][0]["id"],
            "edital-proprio",
        )
        self.assertEqual(coletar.await_args.args[3]["status"], "PUBLICADO")

    def test_dashboard_repassa_falha_do_servico_de_editais(self):
        upstream = JSONResponse(
            status_code=503,
            content={"detail": "Serviço interno indisponível."},
        )
        with patch(
            "app.main._listar_editais",
            new_callable=AsyncMock,
            return_value=upstream,
        ):
            response = self.client.get("/api/v1/dashboard", headers=self.headers)

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "Serviço interno indisponível.")

    def test_correlacao_invalida_e_substituida_antes_do_proxy(self):
        upstream = httpx.Response(200, json={"perguntas": 4})
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream) as chamada:
            response = self.client.get(
                "/api/v1/assistente/metricas",
                headers={**self.headers, "X-Correlation-Id": "invalido"},
            )

        generated_id = response.headers["x-correlation-id"]
        forwarded_headers = proxy.cabecalhos_requisicao(chamada.await_args.args[2])
        self.assertEqual(forwarded_headers["X-Correlation-Id"], generated_id)
        self.assertNotEqual(generated_id, "invalido")

    def test_lista_de_editais_do_gestor_sobrescreve_prefeitura_id(self):
        upstream = httpx.Response(
            200,
            json={"items": [], "paginacao": {"pagina": 1, "tamanho": 20, "total": 0, "totalPaginas": 0}},
        )
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream) as chamada:
            response = self.client.get(
                "/api/v1/editais?prefeituraId=outra-prefeitura&status=PUBLICADO",
                headers=self.headers,
            )

        self.assertEqual(response.status_code, 200)
        parametros = chamada.await_args.kwargs["parametros"]
        self.assertIn(("prefeituraId", "prefeitura-autorizada"), parametros)
        self.assertNotIn(("prefeituraId", "outra-prefeitura"), parametros)

    def test_escola_recebe_somente_itens_dos_proprios_editais(self):
        escola_id = "escola-autorizada"
        editais = [{
            "id": "edital-1",
            "status": "PUBLICADO",
            "itens": [
                {"id": "item-1", "escolaId": escola_id},
                {"id": "item-2", "escolaId": "outra-escola"},
            ],
        }, {
            "id": "edital-2",
            "status": "PUBLICADO",
            "itens": [{"id": "item-3", "escolaId": "outra-escola"}],
        }]
        with patch(
            "app.proxy.coletar_paginas",
            new_callable=AsyncMock,
            return_value=(editais, None),
        ) as coletar:
            response = self.client.get(
                "/api/v1/editais?status=PUBLICADO",
                headers={**self.headers, "X-Authenticated-Role": "escola",
                         "X-Authenticated-Institution": escola_id},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()["items"]], ["edital-1"])
        self.assertEqual(response.json()["items"][0]["itens"], [{"id": "item-1", "escolaId": escola_id}])
        self.assertEqual(coletar.await_args.args[3]["status"], "PUBLICADO")

    def test_escola_nao_consulta_rascunhos(self):
        with patch("app.proxy.coletar_paginas", new_callable=AsyncMock) as coletar:
            response = self.client.get(
                "/api/v1/editais?status=RASCUNHO",
                headers={**self.headers, "X-Authenticated-Role": "escola",
                         "X-Authenticated-Institution": "escola-autorizada"},
            )

        self.assertEqual(response.status_code, 403)
        coletar.assert_not_awaited()

    def test_gestor_nao_consulta_edital_de_outra_prefeitura(self):
        upstream = httpx.Response(
            200,
            json={"id": "edital-externo", "prefeituraId": "outra-prefeitura", "itens": []},
        )
        with patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream):
            response = self.client.get("/api/v1/editais/edital-externo", headers=self.headers)

        self.assertEqual(response.status_code, 404)

    def test_gestor_nao_consulta_proposta_de_outra_prefeitura(self):
        proposta = httpx.Response(200, json={"id": "proposta-1", "editalId": "edital-externo"})
        edital = httpx.Response(
            200,
            json={"id": "edital-externo", "prefeituraId": "outra-prefeitura", "itens": []},
        )
        with patch(
            "app.proxy.chamada",
            new_callable=AsyncMock,
            side_effect=[proposta, edital],
        ):
            response = self.client.get("/api/v1/propostas/proposta-1", headers=self.headers)

        self.assertEqual(response.status_code, 404)

    def test_criacao_de_edital_usa_prefeitura_e_escolas_do_token(self):
        upstream = httpx.Response(201, json={"id": "edital-novo", "status": "RASCUNHO"})
        with patch(
            "app.main._escolas_da_instituicao",
            new_callable=AsyncMock,
            return_value=[{"id": "escola-autorizada"}],
        ), patch("app.proxy.chamada", new_callable=AsyncMock, return_value=upstream) as chamada:
            response = self.client.post(
                "/api/v1/editais",
                headers=self.headers,
                json={
                    "prefeituraId": "outra-prefeitura",
                    "titulo": "Edital de teste",
                    "itens": [{"escolaId": "escola-autorizada"}],
                },
            )

        self.assertEqual(response.status_code, 201)
        payload = json.loads(chamada.await_args.kwargs["corpo"])
        self.assertEqual(payload["prefeituraId"], "prefeitura-autorizada")

    def test_papel_nao_autorizado_nao_aciona_servico(self):
        with patch("app.proxy.chamada", new_callable=AsyncMock) as chamada:
            response = self.client.get(
                "/api/v1/planos-alocacao",
                headers={**self.headers, "X-Authenticated-Role": "produtor"},
            )

        self.assertEqual(response.status_code, 403)
        chamada.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
