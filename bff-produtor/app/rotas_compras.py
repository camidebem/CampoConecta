"""Endpoints de retirada de proposta e liberação de pagamento no BFF Produtor (J-11)."""

import os
import uuid
from uuid import UUID

import httpx
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

COMPRAS_URL = os.environ.get("COMPRAS_URL", "http://compras:8000").rstrip("/")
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
        "x-authenticated-producer",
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
    corpo: bytes | None = None,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.request(
                metodo,
                url,
                content=corpo,
                headers=_headers_repassados(request, cid),
            )
    except httpx.HTTPError:
        return _erro(503, "SERVICO_INDISPONIVEL", "Serviço de Compras indisponível no momento.", cid)

    headers_resp = {"X-Correlation-Id": resp.headers.get("x-correlation-id", cid)}
    loc = resp.headers.get("location")
    if loc:
        headers_resp["Location"] = (
            "/produtor" + loc if loc.startswith("/api/v1/") else loc
        )
    if resp.headers.get("idempotent-replayed"):
        headers_resp["Idempotent-Replayed"] = resp.headers["idempotent-replayed"]

    try:
        conteudo = resp.json()
    except ValueError:
        return _erro(503, "RESPOSTA_INVALIDA", "Resposta inválida do serviço de Compras.", cid)
    return JSONResponse(status_code=resp.status_code, content=conteudo, headers=headers_resp)


@router.post("/propostas/{id}/retiradas", tags=["propostas"])
async def retirar_proposta(
    id: UUID,
    request: Request,
    x_authenticated_role: str | None = Header(default=None),
):
    cid = _cid(request)
    if x_authenticated_role != "produtor":
        return _erro(403, "ACESSO_NEGADO", "Papel não autorizado.", cid)
    return await _repassar(
        request,
        "POST",
        f"{COMPRAS_URL}/api/v1/propostas/{id}/retiradas",
        cid,
        corpo=await request.body(),
    )


@router.get("/compras/{id}/liberacao-pagamento", tags=["compras"])
async def obter_liberacao_pagamento(
    id: UUID,
    request: Request,
    x_authenticated_role: str | None = Header(default=None),
    x_authenticated_producer: str | None = Header(default=None),
):
    cid = _cid(request)
    if x_authenticated_role != "produtor":
        return _erro(403, "ACESSO_NEGADO", "Papel não autorizado.", cid)
    if x_authenticated_producer:
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                resp = await client.get(
                    f"{COMPRAS_URL}/api/v1/compras/{id}",
                    headers=_headers_repassados(request, cid),
                )
            if resp.status_code == 200:
                compra = resp.json()
                if str(compra.get("produtorId")) != x_authenticated_producer:
                    return _erro(403, "ACESSO_NEGADO", "Compra pertence a outro produtor.", cid)
            elif resp.status_code == 404:
                corpo = resp.json()
                if corpo.get("code") == "COMPRA_NAO_ENCONTRADA":
                    return _erro(404, "COMPRA_NAO_ENCONTRADA", "Compra não encontrada.", cid)
        except (httpx.HTTPError, ValueError):
            return _erro(503, "SERVICO_INDISPONIVEL", "Serviço de Compras indisponível.", cid)
    return await _repassar(request, "GET", f"{COMPRAS_URL}/api/v1/compras/{id}/liberacao-pagamento", cid)
