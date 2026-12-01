"""Endpoints de planos, homologação, SAGA, recebimento e pagamento no BFF Prefeitura (J-11)."""

import os
import uuid
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse

EDITAIS_URL = os.environ.get("EDITAIS_URL", "http://editais:8000").rstrip("/")
COMPRAS_URL = os.environ.get("COMPRAS_URL", "http://compras:8000").rstrip("/")
ENTREGAS_URL = os.environ.get("ENTREGAS_URL", "http://entregas:8000").rstrip("/")
TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", "2"))

router = APIRouter()


def _cid(request: Request) -> str:
    try:
        return str(uuid.UUID(request.headers.get("x-correlation-id", "")))
    except ValueError:
        return str(uuid.uuid4())


def _erro(status: int, code: str, message: str, cid: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"code": code, "message": message, "details": [], "correlationId": cid},
        headers={"X-Correlation-Id": cid},
    )


def _headers_repassados(request: Request, cid: str) -> dict[str, str]:
    headers = {"X-Correlation-Id": cid, "Accept": "application/json"}
    for nome in (
        "authorization",
        "content-type",
        "idempotency-key",
        "x-authenticated-subject",
        "x-authenticated-role",
        "x-authenticated-institution",
    ):
        valor = request.headers.get(nome)
        if valor:
            headers[nome] = valor
    return headers


async def _repassar(
    request: Request,
    metodo: str,
    url: str,
    cid: str,
    *,
    params: dict | None = None,
    corpo: bytes | None = None,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.request(
                metodo,
                url,
                params=params,
                content=corpo,
                headers=_headers_repassados(request, cid),
            )
    except httpx.HTTPError:
        return _erro(503, "SERVICO_INDISPONIVEL", "Serviço de domínio indisponível no momento.", cid)

    headers_resp = {"X-Correlation-Id": resp.headers.get("x-correlation-id", cid)}
    loc = resp.headers.get("location")
    if loc:
        headers_resp["Location"] = (
            "/prefeitura" + loc if loc.startswith("/api/v1/") else loc
        )
    if resp.headers.get("idempotent-replayed"):
        headers_resp["Idempotent-Replayed"] = resp.headers["idempotent-replayed"]

    try:
        conteudo = resp.json()
    except ValueError:
        return _erro(503, "RESPOSTA_INVALIDA", "Resposta inválida do serviço de domínio.", cid)
    return JSONResponse(status_code=resp.status_code, content=conteudo, headers=headers_resp)


async def _consultar_json(request: Request, url: str, cid: str) -> tuple[int, dict | None]:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.get(url, headers=_headers_repassados(request, cid))
        return resp.status_code, resp.json()
    except (httpx.HTTPError, ValueError):
        return 503, None


def _exigir_papel(role: str | None, permitidos: set[str], cid: str) -> JSONResponse | None:
    if role not in permitidos:
        return _erro(403, "ACESSO_NEGADO", "Papel não autorizado para esta operação.", cid)
    return None


@router.post("/planos-alocacao", tags=["planos-alocacao"])
async def criar_plano(
    request: Request,
    x_authenticated_role: str | None = Header(default=None),
):
    cid = _cid(request)
    if err := _exigir_papel(x_authenticated_role, {"gestor"}, cid):
        return err
    return await _repassar(request, "POST", f"{COMPRAS_URL}/api/v1/planos-alocacao", cid, corpo=await request.body())


@router.get("/planos-alocacao", tags=["planos-alocacao"])
async def listar_planos(
    request: Request,
    pagina: int = Query(1, ge=1),
    tamanho: int = Query(20, ge=1, le=50),
    editalId: UUID | None = None,
    status: Literal["SUGERIDO", "HOMOLOGADO"] | None = None,
    x_authenticated_role: str | None = Header(default=None),
    x_authenticated_institution: str | None = Header(default=None),
):
    cid = _cid(request)
    if err := _exigir_papel(x_authenticated_role, {"gestor"}, cid):
        return err
    params: dict[str, str | int] = {"pagina": pagina, "tamanho": tamanho}
    if editalId:
        params["editalId"] = str(editalId)
    if status:
        params["status"] = status
    if x_authenticated_institution:
        params["prefeituraId"] = x_authenticated_institution
    return await _repassar(request, "GET", f"{COMPRAS_URL}/api/v1/planos-alocacao", cid, params=params)


async def _verificar_prefeitura_do_plano(
    request: Request,
    plano_id: UUID,
    instituicao: str | None,
    cid: str,
) -> JSONResponse | None:
    if not instituicao:
        return None
    st_plano, plano = await _consultar_json(request, f"{COMPRAS_URL}/api/v1/planos-alocacao/{plano_id}", cid)
    if st_plano == 404:
        return _erro(404, "PLANO_NAO_ENCONTRADO", "Plano de alocação não encontrado.", cid)
    if st_plano >= 500 or plano is None:
        return _erro(503, "SERVICO_INDISPONIVEL", "Serviço de Compras indisponível.", cid)
    st_edital, edital = await _consultar_json(
        request, f"{EDITAIS_URL}/api/v1/editais/{plano['editalId']}", cid
    )
    if st_edital == 200 and edital and str(edital.get("prefeituraId")) != instituicao:
        return _erro(403, "ACESSO_NEGADO", "Plano pertence a outra prefeitura.", cid)
    return None


@router.get("/planos-alocacao/{id}", tags=["planos-alocacao"])
async def obter_plano(
    id: UUID,
    request: Request,
    x_authenticated_role: str | None = Header(default=None),
    x_authenticated_institution: str | None = Header(default=None),
):
    cid = _cid(request)
    if err := _exigir_papel(x_authenticated_role, {"gestor"}, cid):
        return err
    if err := await _verificar_prefeitura_do_plano(request, id, x_authenticated_institution, cid):
        return err
    return await _repassar(request, "GET", f"{COMPRAS_URL}/api/v1/planos-alocacao/{id}", cid)


@router.patch("/planos-alocacao/{id}", tags=["planos-alocacao"])
async def ajustar_plano(
    id: UUID,
    request: Request,
    x_authenticated_role: str | None = Header(default=None),
    x_authenticated_institution: str | None = Header(default=None),
):
    cid = _cid(request)
    if err := _exigir_papel(x_authenticated_role, {"gestor"}, cid):
        return err
    if err := await _verificar_prefeitura_do_plano(request, id, x_authenticated_institution, cid):
        return err
    return await _repassar(
        request, "PATCH", f"{COMPRAS_URL}/api/v1/planos-alocacao/{id}", cid, corpo=await request.body()
    )


@router.post("/planos-alocacao/{id}/homologacoes", tags=["planos-alocacao"])
async def homologar_plano(
    id: UUID,
    request: Request,
    x_authenticated_role: str | None = Header(default=None),
    x_authenticated_institution: str | None = Header(default=None),
):
    cid = _cid(request)
    if err := _exigir_papel(x_authenticated_role, {"gestor"}, cid):
        return err
    if err := await _verificar_prefeitura_do_plano(request, id, x_authenticated_institution, cid):
        return err
    return await _repassar(
        request,
        "POST",
        f"{COMPRAS_URL}/api/v1/planos-alocacao/{id}/homologacoes",
        cid,
        corpo=await request.body(),
    )


@router.get("/compras/{id}/liberacao-pagamento", tags=["compras"])
async def obter_liberacao_pagamento(
    id: UUID,
    request: Request,
    x_authenticated_role: str | None = Header(default=None),
    x_authenticated_institution: str | None = Header(default=None),
):
    cid = _cid(request)
    if err := _exigir_papel(x_authenticated_role, {"gestor"}, cid):
        return err
    if x_authenticated_institution:
        st_comp, compra = await _consultar_json(request, f"{COMPRAS_URL}/api/v1/compras/{id}", cid)
        if st_comp == 200 and compra and compra.get("editalId"):
            st_ed, edital = await _consultar_json(
                request, f"{EDITAIS_URL}/api/v1/editais/{compra['editalId']}", cid
            )
            if st_ed == 200 and edital and str(edital.get("prefeituraId")) != x_authenticated_institution:
                return _erro(403, "ACESSO_NEGADO", "Compra pertence a outra prefeitura.", cid)
        elif st_comp == 404 and compra and compra.get("code") == "COMPRA_NAO_ENCONTRADA":
            return _erro(404, "COMPRA_NAO_ENCONTRADA", "Compra não encontrada.", cid)
    return await _repassar(request, "GET", f"{COMPRAS_URL}/api/v1/compras/{id}/liberacao-pagamento", cid)


@router.get("/compras/{id}/saga", tags=["compras"])
async def obter_saga_compra(
    id: UUID,
    request: Request,
    x_authenticated_role: str | None = Header(default=None),
):
    cid = _cid(request)
    if err := _exigir_papel(x_authenticated_role, {"gestor", "escola"}, cid):
        return err
    return await _repassar(request, "GET", f"{COMPRAS_URL}/api/v1/compras/{id}/saga", cid)


@router.post("/entregas/{id}/recebimentos", tags=["entregas"])
async def confirmar_recebimento(
    id: UUID,
    request: Request,
    x_authenticated_role: str | None = Header(default=None),
):
    cid = _cid(request)
    if err := _exigir_papel(x_authenticated_role, {"escola"}, cid):
        return err
    return await _repassar(
        request,
        "POST",
        f"{ENTREGAS_URL}/api/v1/entregas/{id}/recebimentos",
        cid,
        corpo=await request.body(),
    )
