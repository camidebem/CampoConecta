"""Cliente HTTP do BFF da prefeitura para os serviços internos."""

import json
import logging
import os
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import Response


LOGGER = logging.getLogger(__name__)
PREFIXO_EXTERNO = "/prefeitura"
TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", "2"))
# O assistente gera texto com um LLM local (Ollama, só processador): leva alguns segundos.
# Ele mesmo tem timeout, retry e fallback; o BFF só não pode desistir antes dele.
TIMEOUT_ASSISTENTE = float(os.environ.get("ASSISTENTE_TIMEOUT", "60"))
LIMITE_REGISTROS = 10000
SERVICOS = {
    "editais": os.environ.get("EDITAIS_URL", "http://editais:8000").rstrip("/"),
    "compras": os.environ.get("COMPRAS_URL", "http://compras:8000").rstrip("/"),
    "entregas": os.environ.get("ENTREGAS_URL", "http://entregas:8000").rstrip("/"),
    "assistente": os.environ.get("ASSISTENTE_URL", "").rstrip("/"),
}
HEADERS_REPASSADOS = (
    "authorization",
    "idempotency-key",
    "if-match",
    "if-none-match",
    "prefer",
    # Identidade já validada pelo gateway (ele substitui qualquer valor enviado pelo cliente).
    # Os serviços usam o papel em regras do contrato: por exemplo, Compras nunca mostra o
    # link de liberação de pagamento para a escola.
    "x-authenticated-subject",
    "x-authenticated-role",
    "x-authenticated-institution",
    "x-authenticated-producer",
)
HEADERS_RESPOSTA = (
    "cache-control",
    "etag",
    "idempotent-replayed",
    "vary",
    "x-correlation-id",
)


def _url_externa(valor: str) -> str:
    partes = urlsplit(valor)
    if not partes.path.startswith("/api/v1/"):
        return valor
    return urlunsplit(("", "", f"{PREFIXO_EXTERNO}{partes.path}", partes.query, partes.fragment))


def _reescrever_links(valor: Any) -> Any:
    if isinstance(valor, dict):
        return {
            chave: _url_externa(item) if chave == "href" and isinstance(item, str)
            else _reescrever_links(item)
            for chave, item in valor.items()
        }
    if isinstance(valor, list):
        return [_reescrever_links(item) for item in valor]
    return valor


def cabecalhos_requisicao(request: Request) -> dict[str, str]:
    result = {"X-Correlation-Id": request.state.correlation_id}
    for nome in HEADERS_REPASSADOS:
        valor = request.headers.get(nome)
        if valor:
            result[nome] = valor
    tipo = request.headers.get("content-type")
    if tipo:
        result["Content-Type"] = tipo
    return result


async def chamada(
    servico: str,
    caminho: str,
    request: Request,
    *,
    metodo: str | None = None,
    parametros: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    corpo: bytes | None = None,
) -> httpx.Response:
    base = SERVICOS[servico]
    if not base:
        status = 501 if servico == "assistente" else 503
        detail = "Serviço assistente não configurado nesta composição." if servico == "assistente" else "Serviço interno não configurado."
        raise HTTPException(status_code=status, detail=detail)
    query = list(request.query_params.multi_items()) if parametros is None else list(parametros.items() if isinstance(parametros, Mapping) else parametros)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_ASSISTENTE if servico == "assistente" else TIMEOUT) as client:
            return await client.request(
                metodo or request.method,
                f"{base}/api/v1/{caminho.lstrip('/')}",
                params=query,
                headers=cabecalhos_requisicao(request),
                content=await request.body() if corpo is None and (metodo or request.method) != "GET" else corpo,
            )
    except httpx.HTTPError as exc:
        LOGGER.exception("Falha ao consultar o serviço interno %s.", servico)
        raise HTTPException(status_code=503, detail="Serviço interno indisponível.") from exc


def _headers_resposta(response: httpx.Response, request: Request) -> dict[str, str]:
    headers = {"X-Correlation-Id": response.headers.get("x-correlation-id", request.state.correlation_id)}
    for nome in HEADERS_RESPOSTA:
        valor = response.headers.get(nome)
        if valor:
            headers[nome] = valor
    location = response.headers.get("location")
    if location:
        headers["Location"] = _url_externa(location)
    content_type = response.headers.get("content-type")
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def repassar(response: httpx.Response, request: Request) -> Response:
    headers = _headers_resposta(response, request)
    if "application/json" not in response.headers.get("content-type", ""):
        return Response(content=response.content, status_code=response.status_code, headers=headers)
    try:
        payload = _reescrever_links(response.json())
    except ValueError:
        return Response(content=response.content, status_code=response.status_code, headers=headers)
    return Response(
        content=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        status_code=response.status_code,
        headers=headers,
        media_type="application/json",
    )


async def json_resposta(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Serviço interno retornou JSON inválido.") from exc


def paginar(
    itens: list[dict[str, Any]],
    request: Request,
    *,
    chave: str,
    ordenar_por: str = "id",
) -> dict[str, Any]:
    try:
        pagina = int(request.query_params.get("pagina", "1"))
        tamanho = int(request.query_params.get("tamanho", "20"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Parâmetros de paginação inválidos.") from exc
    if pagina < 1 or not 1 <= tamanho <= 50:
        raise HTTPException(status_code=400, detail="Parâmetros de paginação fora do limite.")
    if len(itens) > LIMITE_REGISTROS:
        raise HTTPException(status_code=503, detail="Composição excedeu o limite de registros.")

    direcao = request.query_params.get("direcao", "ASC").upper()
    if direcao not in {"ASC", "DESC"}:
        raise HTTPException(status_code=400, detail="Direção de ordenação inválida.")
    def obter_valor(item: dict[str, Any]) -> str:
        valor: Any = item
        for parte in chave.split("."):
            valor = valor.get(parte, "") if isinstance(valor, dict) else ""
        return str(valor)

    itens.sort(key=obter_valor, reverse=direcao == "DESC")
    total = len(itens)
    inicio = (pagina - 1) * tamanho
    return {
        "items": itens[inicio:inicio + tamanho],
        "paginacao": {
            "pagina": pagina,
            "tamanho": tamanho,
            "total": total,
            "totalPaginas": (total + tamanho - 1) // tamanho,
        },
    }


async def coletar_paginas(
    servico: str,
    caminho: str,
    request: Request,
    parametros: Mapping[str, str],
) -> tuple[list[dict[str, Any]] | None, httpx.Response | None]:
    itens: list[dict[str, Any]] = []
    pagina = 1
    while True:
        query = [*parametros.items(), ("pagina", str(pagina)), ("tamanho", "50")]
        response = await chamada(servico, caminho, request, metodo="GET", parametros=query)
        if response.status_code >= 400:
            return None, response
        payload = await json_resposta(response)
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise HTTPException(status_code=502, detail="Serviço interno retornou uma página inválida.")
        itens.extend(item for item in payload["items"] if isinstance(item, dict))
        if len(itens) > LIMITE_REGISTROS:
            raise HTTPException(status_code=503, detail="Composição excedeu o limite de registros.")
        paginacao = payload.get("paginacao", {})
        total_paginas = paginacao.get("totalPaginas", pagina)
        if not isinstance(total_paginas, int) or pagina >= total_paginas:
            return itens, None
        pagina += 1
