"""BFF móvel do produtor."""

import asyncio
import json
import os
import uuid

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from . import proxy

app = FastAPI(title="CampoConecta - BFF Produtor", version="1.0.0")
EDITAIS_URL = os.environ.get("EDITAIS_URL", "http://editais:8000").rstrip("/")
OFERTAS_URL = os.environ.get("OFERTAS_URL", "http://ofertas:8000").rstrip("/")
TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", "2"))


@app.middleware("http")
async def correlation(request: Request, call_next):
    try:
        correlation_id = str(uuid.UUID(request.headers.get("x-correlation-id", "")))
    except ValueError:
        correlation_id = str(uuid.uuid4())
    request.state.correlation_id = correlation_id
    response = await call_next(request)
    response.headers["X-Correlation-Id"] = correlation_id
    return response


async def consulta(base: str, caminho: str, authorization: str | None, correlation_id: str):
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(
                f"{base}/api/v1/{caminho}",
                headers={
                    "Authorization": authorization or "",
                    "X-Correlation-Id": correlation_id,
                },
            )
        if response.status_code >= 400:
            raise HTTPException(status_code=503, detail="Fonte interna indisponível.")
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Fonte interna indisponível.") from exc


@app.get("/health")
def health():
    return {"status": "ok", "servico": "bff-produtor"}


@app.get("/api/v1/inicio")
async def inicio(
    request: Request,
    authorization: str | None = Header(default=None),
    x_authenticated_role: str | None = Header(default=None),
    x_authenticated_producer: str | None = Header(default=None),
):
    if x_authenticated_role != "produtor":
        raise HTTPException(status_code=403, detail="Papel não autorizado.")
    correlation_id = request.state.correlation_id

    editais = await consulta(EDITAIS_URL, "editais?pagina=1&tamanho=50&status=PUBLICADO",
                             authorization, correlation_id)
    ofertas = await consulta(OFERTAS_URL, "ofertas?pagina=1&tamanho=50&ativa=true",
                             authorization, correlation_id)
    produtor_id = x_authenticated_producer or ""
    itens_oferta = ofertas.get("items", [])
    ofertas_do_produtor = [
        item for item in itens_oferta
        if item.get("produtorId") == produtor_id
    ]
    return {
        "cliente": "produtor",
        "produtorId": produtor_id,
        "inicio": {
            "editaisPublicados": editais.get("paginacao", {}).get("total", 0),
            "ofertasAtivas": len(ofertas_do_produtor),
            "proximosEditais": editais.get("items", [])[:3],
            "ofertas": ofertas_do_produtor[:3],
        },
    }


ROTAS_PROXY = [
    ("GET", "/editais", "editais", {"produtor"}),
    ("GET", "/editais/{id}", "editais", {"produtor"}),
    ("POST", "/produtores", "ofertas", {"produtor"}),
    ("GET", "/produtores/{id}", "ofertas", {"produtor"}),
    ("PATCH", "/produtores/{id}", "ofertas", {"produtor"}),
    ("POST", "/ofertas", "ofertas", {"produtor"}),
    ("GET", "/ofertas", "ofertas", {"produtor"}),
    ("GET", "/ofertas/{id}", "ofertas", {"produtor"}),
    ("PATCH", "/ofertas/{id}", "ofertas", {"produtor"}),
    ("GET", "/reservas/{id}", "ofertas", {"produtor"}),
    ("POST", "/propostas", "compras", {"produtor"}),
    ("GET", "/propostas", "compras", {"produtor"}),
    ("GET", "/propostas/{id}", "compras", {"produtor"}),
    ("POST", "/propostas/{id}/retiradas", "compras", {"produtor"}),
    ("GET", "/compras", "compras", {"produtor"}),
    ("GET", "/compras/{id}", "compras", {"produtor"}),
    ("GET", "/compras/{id}/acompanhamento", "compras", {"produtor"}),
    ("GET", "/compras/{id}/liberacao-pagamento", "compras", {"produtor"}),
    ("GET", "/entregas", "entregas", {"produtor"}),
    ("GET", "/entregas/{id}", "entregas", {"produtor"}),
]


def _papel(request: Request, permitidos: set[str]) -> str:
    papel = request.headers.get("x-authenticated-role")
    if papel not in permitidos:
        raise HTTPException(status_code=403, detail="Papel não autorizado.")
    return papel


async def _validar_oferta_do_produtor(request: Request, oferta_id: str) -> Response | None:
    resposta_oferta = await proxy.chamada(
        "ofertas", f"ofertas/{oferta_id}", request, metodo="GET", parametros=[],
    )
    if resposta_oferta.status_code >= 400:
        return proxy.repassar(resposta_oferta, request)
    oferta = await proxy.json_resposta(resposta_oferta)
    if oferta.get("produtorId") != request.headers.get("x-authenticated-producer"):
        raise HTTPException(status_code=404, detail="Recurso não encontrado.")
    return None


async def _validar_reserva_do_produtor(request: Request, reserva_id: str) -> Response | None:
    resposta_reserva = await proxy.chamada(
        "ofertas", f"reservas/{reserva_id}", request, metodo="GET", parametros=[],
    )
    if resposta_reserva.status_code >= 400:
        return proxy.repassar(resposta_reserva, request)
    reserva = await proxy.json_resposta(resposta_reserva)
    oferta_id = reserva.get("ofertaId")
    if not oferta_id:
        raise HTTPException(status_code=502, detail="Reserva retornada sem oferta associada.")
    return await _validar_oferta_do_produtor(request, str(oferta_id))


async def _pergunta_assistente(request: Request) -> Response:
    _papel(request, {"produtor"})
    produtor_id = request.headers.get("x-authenticated-producer")
    if not produtor_id:
        raise HTTPException(status_code=403, detail="Produtor ausente no token.")
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Corpo JSON inválido.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Corpo JSON inválido.")
    payload["produtorId"] = produtor_id
    corpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    response = await proxy.chamada(
        "assistente", "perguntas", request, metodo="POST", parametros=[], corpo=corpo,
    )
    return proxy.repassar(response, request)


async def _listar_editais(request: Request) -> Response:
    _papel(request, {"produtor"})
    status_solicitado = request.query_params.get("status")
    status_permitidos = {"PUBLICADO", "ENCERRADO"}
    if status_solicitado and status_solicitado not in status_permitidos:
        raise HTTPException(status_code=404, detail="Edital não encontrado.")
    status_consulta = [status_solicitado] if status_solicitado else sorted(status_permitidos)
    filtros = {
        chave: request.query_params[chave]
        for chave in ("produto",)
        if request.query_params.get(chave)
    }
    resultados = await asyncio.gather(*(
        proxy.coletar_paginas(
            "editais", "editais", request, {**filtros, "status": status},
        )
        for status in status_consulta
    ))
    editais: list[dict] = []
    for encontrados, falha in resultados:
        if falha:
            return proxy.repassar(falha, request)
        editais.extend(encontrados or [])
    return JSONResponse(
        proxy.paginar(editais, request, chave="id"),
        headers={"X-Correlation-Id": request.state.correlation_id},
    )


async def _despachar_proxy(request: Request, template: str, servico: str) -> Response:
    caminho = template.format(**request.path_params)
    produtor_id = request.headers.get("x-authenticated-producer", "")
    parametros = list(request.query_params.multi_items())
    corpo = None

    if template in {"/produtores/{id}", "/ofertas/{id}"}:
        recurso_id = request.path_params["id"]
        if template == "/produtores/{id}" and recurso_id != produtor_id:
            raise HTTPException(status_code=404, detail="Recurso não encontrado.")
        if template == "/ofertas/{id}":
            falha = await _validar_oferta_do_produtor(request, recurso_id)
            if falha:
                return falha

    if template == "/reservas/{id}":
        falha = await _validar_reserva_do_produtor(request, request.path_params["id"])
        if falha:
            return falha

    if request.method == "GET" and template in {"/propostas", "/compras", "/entregas"}:
        parametros = [(chave, valor) for chave, valor in parametros if chave != "produtorId"]
        parametros.append(("produtorId", produtor_id))
    if request.method == "GET" and template == "/editais":
        return await _listar_editais(request)
    if request.method == "GET" and template == "/ofertas":
        parametros = [(chave, valor) for chave, valor in parametros if chave != "produtorId"]
        parametros.append(("produtorId", produtor_id))

    if request.method == "POST" and template == "/ofertas":
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Corpo JSON inválido.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Corpo JSON inválido.")
        payload["produtorId"] = produtor_id
        corpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    if request.method == "GET" and template == "/editais/{id}":
        response = await proxy.chamada(
            "editais", caminho, request, metodo="GET", parametros=[],
        )
        if response.status_code >= 400:
            return proxy.repassar(response, request)
        edital = await proxy.json_resposta(response)
        if edital.get("status") not in {"PUBLICADO", "ENCERRADO"}:
            raise HTTPException(status_code=404, detail="Edital não encontrado.")
        return proxy.repassar(response, request)

    if template in {"/propostas/{id}", "/propostas/{id}/retiradas"}:
        proposta_response = await proxy.chamada(
            "compras",
            f"propostas/{request.path_params['id']}",
            request,
            metodo="GET",
            parametros=[],
        )
        if proposta_response.status_code >= 400:
            return proxy.repassar(proposta_response, request)
        proposta = await proxy.json_resposta(proposta_response)
        if not isinstance(proposta, dict):
            raise HTTPException(status_code=502, detail="Serviço interno retornou proposta inválida.")
        if proposta.get("produtorId") != produtor_id:
            raise HTTPException(status_code=404, detail="Proposta não encontrada.")
        if request.method == "GET":
            return proxy.repassar(proposta_response, request)

    response = await proxy.chamada(
        servico, caminho, request, parametros=parametros, corpo=corpo,
    )
    return proxy.repassar(response, request)


def _registrar_rota(metodo: str, template: str, servico: str, papeis: set[str]) -> None:
    async def executar(request: Request, id: str | None = None):
        _papel(request, papeis)
        return await _despachar_proxy(request, template, servico)

    executar.__name__ = f"proxy_{metodo.lower()}_{template.strip('/').replace('/', '_').replace('{id}', 'id')}"
    if "{id}" in template:
        app.add_api_route(f"/api/v1{template}", executar, methods=[metodo], name=executar.__name__)
    else:
        async def executar_sem_id(request: Request):
            _papel(request, papeis)
            return await _despachar_proxy(request, template, servico)

        executar_sem_id.__name__ = executar.__name__
        app.add_api_route(f"/api/v1{template}", executar_sem_id, methods=[metodo], name=executar.__name__)


for _metodo, _caminho, _servico, _papeis in ROTAS_PROXY:
    _registrar_rota(_metodo, _caminho, _servico, _papeis)


@app.post("/api/v1/assistente/perguntas")
async def pergunta_assistente(request: Request):
    return await _pergunta_assistente(request)
