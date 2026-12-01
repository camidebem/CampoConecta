"""BFF do portal de prefeitura e escola."""

import asyncio
import json
import os
import uuid
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from . import proxy, rotas_saga

app = FastAPI(title="CampoConecta - BFF Prefeitura", version="1.0.0")
COMPRAS_URL = os.environ.get("COMPRAS_URL", "http://compras:8000").rstrip("/")
ENTREGAS_URL = os.environ.get("ENTREGAS_URL", "http://entregas:8000").rstrip("/")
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


async def consulta_health(base: str, authorization: str | None, correlation_id: str):
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(
                f"{base}/health",
                headers={
                    "Authorization": authorization or "",
                    "X-Correlation-Id": correlation_id,
                },
            )
        if response.status_code >= 400:
            return {"status": "indisponivel"}
        return response.json()
    except (httpx.HTTPError, ValueError):
        return {"status": "indisponivel"}


@app.get("/health")
def health():
    return {"status": "ok", "servico": "bff-prefeitura"}


@app.get("/api/v1/dashboard")
async def dashboard(
    request: Request,
    authorization: str | None = Header(default=None),
    x_authenticated_role: str | None = Header(default=None),
    x_authenticated_institution: str | None = Header(default=None),
):
    if x_authenticated_role not in {"gestor", "escola"}:
        raise HTTPException(status_code=403, detail="Papel não autorizado.")
    correlation_id = request.state.correlation_id

    if not x_authenticated_institution:
        raise HTTPException(status_code=403, detail="Instituição ausente no token.")
    editais_response = await _listar_editais(request, status_solicitado="PUBLICADO")
    if editais_response.status_code >= 400:
        return editais_response
    try:
        editais = json.loads(editais_response.body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=502, detail="Serviço interno retornou JSON inválido.") from exc
    if not isinstance(editais, dict):
        raise HTTPException(status_code=502, detail="Serviço interno retornou uma página inválida.")
    compras_health = await consulta_health(COMPRAS_URL, authorization, correlation_id)
    entregas_health = await consulta_health(ENTREGAS_URL, authorization, correlation_id)
    return {
        "cliente": "prefeitura",
        "papel": x_authenticated_role,
        "instituicaoId": x_authenticated_institution,
        "dashboard": {
            "editaisPublicados": editais.get("paginacao", {}).get("total", 0),
            "itens": editais.get("items", [])[:10],
            "compras": {"status": compras_health.get("status", "indisponivel")},
            "entregas": {"status": entregas_health.get("status", "indisponivel")},
        },
        "fontes": ["editais", "compras", "entregas"],
    }


ROTAS_PROXY = [
    ("POST", "/prefeituras", "editais", {"gestor"}),
    ("GET", "/prefeituras/{id}", "editais", {"gestor"}),
    ("POST", "/escolas", "editais", {"gestor"}),
    ("GET", "/escolas", "editais", {"gestor", "escola"}),
    ("GET", "/escolas/{id}", "editais", {"gestor", "escola"}),
    ("POST", "/editais", "editais", {"gestor"}),
    ("GET", "/editais", "editais", {"gestor", "escola"}),
    ("GET", "/editais/{id}", "editais", {"gestor", "escola"}),
    ("PATCH", "/editais/{id}", "editais", {"gestor"}),
    ("POST", "/editais/{id}/publicacoes", "editais", {"gestor"}),
    ("POST", "/editais/{id}/encerramentos", "editais", {"gestor"}),
    ("GET", "/propostas", "compras", {"gestor"}),
    ("GET", "/propostas/{id}", "compras", {"gestor"}),
    ("GET", "/compras", "compras", {"gestor", "escola"}),
    ("GET", "/compras/{id}", "compras", {"gestor", "escola"}),
    ("GET", "/compras/{id}/acompanhamento", "compras", {"gestor", "escola"}),
    ("POST", "/capacidades", "entregas", {"gestor"}),
    ("GET", "/capacidades", "entregas", {"gestor"}),
    ("GET", "/capacidades/{id}", "entregas", {"gestor"}),
    ("PATCH", "/capacidades/{id}", "entregas", {"gestor"}),
    ("GET", "/entregas", "entregas", {"gestor", "escola"}),
    ("GET", "/entregas/{id}", "entregas", {"gestor", "escola"}),
]


def _papel(request: Request, permitidos: set[str]) -> str:
    papel = request.headers.get("x-authenticated-role")
    if papel not in permitidos:
        raise HTTPException(status_code=403, detail="Papel não autorizado.")
    return papel


async def _escolas_da_instituicao(request: Request) -> list[dict[str, Any]] | Response:
    instituicao_id = request.headers.get("x-authenticated-institution", "")
    if not instituicao_id:
        raise HTTPException(status_code=403, detail="Instituição ausente no token.")
    escolas, falha = await proxy.coletar_paginas(
        "editais", "escolas", request, {"prefeituraId": instituicao_id},
    )
    if falha:
        return proxy.repassar(falha, request)
    return escolas or []


async def _listar_escolas(request: Request) -> Response:
    papel = _papel(request, {"gestor", "escola"})
    instituicao_id = request.headers.get("x-authenticated-institution", "")
    if not instituicao_id:
        raise HTTPException(status_code=403, detail="Instituição ausente no token.")
    if papel == "gestor":
        parametros = [
            (chave, valor) for chave, valor in request.query_params.multi_items()
            if chave != "prefeituraId"
        ]
        response = await proxy.chamada(
            "editais", "escolas", request,
            parametros=[*parametros, ("prefeituraId", instituicao_id)],
        )
        return proxy.repassar(response, request)

    response = await proxy.chamada("editais", f"escolas/{instituicao_id}", request, metodo="GET", parametros=[])
    if response.status_code >= 400:
        return proxy.repassar(response, request)
    escola = await proxy.json_resposta(response)
    return JSONResponse({
        "items": [escola],
        "paginacao": {"pagina": 1, "tamanho": 1, "total": 1, "totalPaginas": 1},
    }, headers={"X-Correlation-Id": request.state.correlation_id})


async def _listar_propostas(request: Request) -> Response:
    _papel(request, {"gestor"})
    resposta_editais, falha_editais = await proxy.coletar_paginas(
        "editais", "editais", request,
        {"prefeituraId": request.headers["x-authenticated-institution"]},
    )
    if falha_editais:
        return proxy.repassar(falha_editais, request)

    filtro_edital = request.query_params.get("editalId")
    ids_editais = {item.get("id") for item in resposta_editais or []}
    if filtro_edital:
        ids_editais.intersection_update({filtro_edital})
    if not ids_editais:
        return JSONResponse(proxy.paginar([], request, chave="id"))

    parametros_comuns = {}
    status = request.query_params.get("status")
    if status:
        parametros_comuns["status"] = status

    semaforo = asyncio.Semaphore(8)

    async def buscar(edital_id: str):
        async with semaforo:
            return await proxy.coletar_paginas(
                "compras", "propostas", request,
                {**parametros_comuns, "editalId": edital_id},
            )

    resultados = await asyncio.gather(*(buscar(str(edital_id)) for edital_id in ids_editais))
    itens: list[dict[str, Any]] = []
    for encontrados, falha in resultados:
        if falha:
            return proxy.repassar(falha, request)
        itens.extend(encontrados or [])
    pagina = proxy.paginar(itens, request, chave="id")
    return JSONResponse(pagina, headers={"X-Correlation-Id": request.state.correlation_id})


async def _listar_editais(request: Request, status_solicitado: str | None = None) -> Response:
    papel = _papel(request, {"gestor", "escola"})
    instituicao_id = request.headers.get("x-authenticated-institution", "")
    if not instituicao_id:
        raise HTTPException(status_code=403, detail="Instituição ausente no token.")

    if papel == "gestor":
        parametros = [
            (chave, valor) for chave, valor in request.query_params.multi_items()
            if chave not in {"prefeituraId", "status"}
        ]
        if status_solicitado or request.query_params.get("status"):
            parametros.append(("status", status_solicitado or request.query_params["status"]))
        parametros.append(("prefeituraId", instituicao_id))
        response = await proxy.chamada(
            "editais", "editais", request, metodo="GET", parametros=parametros,
        )
        return proxy.repassar(response, request)

    status_solicitado = status_solicitado or request.query_params.get("status")
    status_permitidos = {"PUBLICADO", "ENCERRADO"}
    if status_solicitado and status_solicitado not in status_permitidos:
        raise HTTPException(status_code=403, detail="A escola não pode consultar rascunhos.")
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
    editais: list[dict[str, Any]] = []
    for encontrados, falha in resultados:
        if falha:
            return proxy.repassar(falha, request)
        for edital in encontrados or []:
            itens = [
                item for item in edital.get("itens", [])
                if item.get("escolaId") == instituicao_id
            ]
            if itens:
                editais.append({**edital, "itens": itens})

    return JSONResponse(
        proxy.paginar(editais, request, chave="id"),
        headers={"X-Correlation-Id": request.state.correlation_id},
    )


async def _escolas_permitidas(request: Request, papel: str) -> set[str] | Response:
    """Escolas cujas compras o usuário pode ver: a própria (escola) ou as da prefeitura (gestor)."""
    instituicao_id = request.headers.get("x-authenticated-institution", "")
    if not instituicao_id:
        raise HTTPException(status_code=403, detail="Instituição ausente no token.")
    if papel == "escola":
        return {instituicao_id}
    escolas = await _escolas_da_instituicao(request)
    if isinstance(escolas, Response):
        return escolas
    return {str(escola.get("id")) for escola in escolas}


async def _listar_compras(request: Request) -> Response:
    papel = _papel(request, {"gestor", "escola"})
    permitidas = await _escolas_permitidas(request, papel)
    if isinstance(permitidas, Response):
        return permitidas
    filtros = {
        chave: request.query_params[chave]
        for chave in ("status", "editalId", "produtorId")
        if request.query_params.get(chave)
    }
    filtro_escola = request.query_params.get("escolaId")
    if papel == "escola":
        filtros["escolaId"] = next(iter(permitidas))
    elif filtro_escola:
        if filtro_escola not in permitidas:
            return JSONResponse(proxy.paginar([], request, chave="id"))
        filtros["escolaId"] = filtro_escola
    compras, falha = await proxy.coletar_paginas("compras", "compras", request, filtros)
    if falha:
        return proxy.repassar(falha, request)
    visiveis = [c for c in compras or [] if str(c.get("escolaId")) in permitidas]
    return JSONResponse(
        proxy.paginar(visiveis, request, chave="id"),
        headers={"X-Correlation-Id": request.state.correlation_id},
    )


async def _verificar_compra(request: Request, papel: str, compra_id: str) -> Response | None:
    """404 se a compra não for de uma escola que o usuário pode ver (não revela que ela existe)."""
    permitidas = await _escolas_permitidas(request, papel)
    if isinstance(permitidas, Response):
        return permitidas
    response = await proxy.chamada("compras", f"compras/{compra_id}", request, metodo="GET", parametros=[])
    if response.status_code >= 400:
        return proxy.repassar(response, request)
    compra = await proxy.json_resposta(response)
    if str(compra.get("escolaId")) not in permitidas:
        raise HTTPException(status_code=404, detail="Compra não encontrada.")
    return None


async def _consultar_edital(request: Request, edital_id: str) -> tuple[dict[str, Any] | None, Response | None]:
    response = await proxy.chamada(
        "editais", f"editais/{edital_id}", request, metodo="GET", parametros=[],
    )
    if response.status_code >= 400:
        return None, proxy.repassar(response, request)
    return await proxy.json_resposta(response), None


async def _listar_capacidades(request: Request) -> Response:
    _papel(request, {"gestor"})
    escolas_resultado = await _escolas_da_instituicao(request)
    if isinstance(escolas_resultado, Response):
        return escolas_resultado

    escola_filtro = request.query_params.get("escolaId")
    escolas = [
        escola for escola in escolas_resultado
        if not escola_filtro or escola.get("id") == escola_filtro
    ]
    if escola_filtro and not escolas:
        return JSONResponse(proxy.paginar([], request, chave="id"))

    filtros = {
        nome: request.query_params[nome]
        for nome in ("inicioDesde", "inicioAte")
        if request.query_params.get(nome)
    }
    semaforo = asyncio.Semaphore(8)

    async def buscar(escola: dict[str, Any]):
        escola_id = escola.get("id")
        if not escola_id:
            return [], None
        async with semaforo:
            return await proxy.coletar_paginas(
                "entregas", "capacidades", request,
                {**filtros, "escolaId": str(escola_id)},
            )

    resultados = await asyncio.gather(*(buscar(escola) for escola in escolas))
    capacidades: list[dict[str, Any]] = []
    for encontradas, falha in resultados:
        if falha:
            return proxy.repassar(falha, request)
        capacidades.extend(encontradas or [])

    ordenar_por = request.query_params.get("ordenarPor", "id")
    if ordenar_por not in {"id", "janelaInicio"}:
        raise HTTPException(status_code=400, detail="Ordenação de capacidades inválida.")
    chave = "janela.inicio" if ordenar_por == "janelaInicio" else "id"
    pagina = proxy.paginar(capacidades, request, chave=chave)
    return JSONResponse(pagina, headers={"X-Correlation-Id": request.state.correlation_id})


async def _despachar_proxy(request: Request, template: str, servico: str) -> Response:
    papel = request.headers.get("x-authenticated-role", "")
    parametros = list(request.query_params.multi_items())
    caminho = template.format(**request.path_params)
    corpo = None

    if template == "/escolas" and request.method == "GET":
        return await _listar_escolas(request)
    if template == "/editais" and request.method == "GET":
        return await _listar_editais(request)
    if template == "/propostas" and request.method == "GET":
        return await _listar_propostas(request)
    if template == "/capacidades" and request.method == "GET":
        return await _listar_capacidades(request)
    if template == "/compras" and request.method == "GET":
        return await _listar_compras(request)
    if template in ("/compras/{id}", "/compras/{id}/acompanhamento") and request.method == "GET":
        falha = await _verificar_compra(request, papel, request.path_params["id"])
        if falha:
            return falha

    if template == "/entregas" and request.method == "GET":
        instituicao_id = request.headers.get("x-authenticated-institution", "")
        if papel == "escola":
            if not instituicao_id:
                raise HTTPException(status_code=403, detail="Instituição ausente no token.")
            parametros = [(k, v) for k, v in parametros if k != "escolaId"]
            parametros.append(("escolaId", instituicao_id))
        else:
            # Gestor: só as entregas das escolas da própria prefeitura.
            permitidas = await _escolas_permitidas(request, papel)
            if isinstance(permitidas, Response):
                return permitidas
            filtros = {k: v for k, v in request.query_params.items() if k not in {"pagina", "tamanho", "direcao"}}
            entregas, falha = await proxy.coletar_paginas("entregas", "entregas", request, filtros)
            if falha:
                return proxy.repassar(falha, request)
            visiveis = [e for e in entregas or [] if str(e.get("escolaId")) in permitidas]
            return JSONResponse(
                proxy.paginar(visiveis, request, chave="id"),
                headers={"X-Correlation-Id": request.state.correlation_id},
            )

    if template == "/editais" and request.method == "POST":
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Corpo JSON inválido.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Corpo JSON inválido.")
        instituicao_id = request.headers.get("x-authenticated-institution", "")
        if not instituicao_id:
            raise HTTPException(status_code=403, detail="Instituição ausente no token.")
        payload["prefeituraId"] = instituicao_id
        escolas = await _escolas_da_instituicao(request)
        if isinstance(escolas, Response):
            return escolas
        escolas_validas = {escola.get("id") for escola in escolas}
        itens = payload.get("itens", [])
        if not isinstance(itens, list) or any(not isinstance(item, dict) for item in itens):
            raise HTTPException(status_code=400, detail="Itens do edital inválidos.")
        if any(item.get("escolaId") not in escolas_validas for item in itens):
            raise HTTPException(status_code=404, detail="Escola não encontrada nesta prefeitura.")
        corpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    if template.startswith("/editais/{id}") and request.method != "GET":
        edital, falha = await _consultar_edital(request, request.path_params["id"])
        if falha:
            return falha
        if edital.get("prefeituraId") != request.headers.get("x-authenticated-institution"):
            raise HTTPException(status_code=404, detail="Edital não encontrado nesta prefeitura.")

    if template == "/editais/{id}" and request.method == "GET":
        edital, falha = await _consultar_edital(request, request.path_params["id"])
        if falha:
            return falha
        instituicao_id = request.headers.get("x-authenticated-institution", "")
        if papel == "gestor":
            if not instituicao_id:
                raise HTTPException(status_code=403, detail="Instituição ausente no token.")
            if edital.get("prefeituraId") != instituicao_id:
                raise HTTPException(status_code=404, detail="Edital não encontrado nesta prefeitura.")
        else:
            if not instituicao_id:
                raise HTTPException(status_code=403, detail="Instituição ausente no token.")
            itens = [
                item for item in edital.get("itens", [])
                if item.get("escolaId") == instituicao_id
            ]
            if edital.get("status") not in {"PUBLICADO", "ENCERRADO"} or not itens:
                raise HTTPException(status_code=404, detail="Edital não encontrado.")
            edital = {**edital, "itens": itens}
        return JSONResponse(edital, headers={"X-Correlation-Id": request.state.correlation_id})

    if template == "/propostas/{id}" and request.method == "GET":
        response = await proxy.chamada(
            "compras", caminho, request, metodo="GET", parametros=[],
        )
        if response.status_code >= 400:
            return proxy.repassar(response, request)
        proposta = await proxy.json_resposta(response)
        if not isinstance(proposta, dict) or not proposta.get("editalId"):
            raise HTTPException(status_code=502, detail="Serviço interno retornou proposta inválida.")
        edital, falha = await _consultar_edital(request, str(proposta["editalId"]))
        if falha:
            return falha
        instituicao_id = request.headers.get("x-authenticated-institution", "")
        if not instituicao_id:
            raise HTTPException(status_code=403, detail="Instituição ausente no token.")
        if edital.get("prefeituraId") != instituicao_id:
            raise HTTPException(status_code=404, detail="Proposta não encontrada.")
        return proxy.repassar(response, request)

    if template == "/capacidades" and request.method == "POST":
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Corpo JSON inválido.") from exc
        if not isinstance(payload, dict) or not payload.get("escolaId"):
            raise HTTPException(status_code=400, detail="escolaId é obrigatório.")
        escolas = await _escolas_da_instituicao(request)
        if isinstance(escolas, Response):
            return escolas
        if not any(escola.get("id") == payload["escolaId"] for escola in escolas):
            raise HTTPException(status_code=404, detail="Escola não encontrada nesta prefeitura.")
        corpo = json.dumps(payload, ensure_ascii=False).encode("utf-8")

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


@app.get("/api/v1/assistente/metricas")
async def metricas_assistente(request: Request):
    _papel(request, {"gestor"})
    response = await proxy.chamada("assistente", "metricas", request, metodo="GET", parametros=[])
    return proxy.repassar(response, request)


app.include_router(rotas_saga.router, prefix="/api/v1")
