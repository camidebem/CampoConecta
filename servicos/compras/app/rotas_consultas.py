"""Consultas de Compras (contrato da Parte 2).

GET /propostas      lista paginada, filtros editalId, status e produtorId
GET /compras        lista paginada, filtros status, editalId, escolaId e produtorId
GET /compras/{id}   compra com o estado da SAGA e links HATEOAS

O escopo por papel (produtor: só as suas; escola: só as da própria escola; gestor: só as da sua
prefeitura) é aplicado pelo BFF, que repassa o vínculo autenticado nos filtros. As consultas leem o
modelo de escrita (compra + saga_compra), nunca a projeção de leitura, como exige o contrato.
"""

from decimal import Decimal
from math import ceil
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request

from . import db
from .erros import ErroApi, resposta_erro
from .rotas import _proposta

router = APIRouter()

# compra + estado da SAGA (saga_compra, J-05) + se a liberação de pagamento existe (J-10).
CONSULTA_COMPRA = """
    SELECT c.*, s.estado AS estado_saga, (l.id IS NOT NULL) AS pagamento_liberado
      FROM compra c
      LEFT JOIN saga_compra s ON s.compra_id = c.id
      LEFT JOIN liberacao_pagamento l ON l.compra_id = c.id
"""


def _links(l: dict, papel: str | None) -> dict:
    """HATEOAS do contrato: self e acompanhamento sempre; liberacao-pagamento só se a compra
    foi RECEBIDA, a liberação existe e quem consulta não é a escola. Não há links de outros serviços."""
    base = f"/api/v1/compras/{l['id']}"
    links = {"self": {"href": base, "method": "GET"},
             "acompanhamento": {"href": f"{base}/acompanhamento", "method": "GET"}}
    if l["status"] == "RECEBIDA" and l["pagamento_liberado"] and papel != "escola":
        links["liberacao-pagamento"] = {"href": f"{base}/liberacao-pagamento", "method": "GET"}
    return links


def _compra(l: dict, papel: str | None) -> dict:
    valor_total = (Decimal(l["quantidade"]) * Decimal(l["preco_unitario"])).quantize(Decimal("0.01"))
    return {
        "id": str(l["id"]),
        "planoItemId": str(l["plano_item_id"]),
        "propostaId": str(l["proposta_id"]),
        "editalId": str(l["edital_id"]),
        "itemEditalId": str(l["item_edital_id"]),
        "produtorId": str(l["produtor_id"]),
        "escolaId": str(l["escola_id"]),
        "quantidade": {"valor": format(l["quantidade"], ".2f"), "unidade": l["unidade"]},
        "precoUnitario": {"valor": format(l["preco_unitario"], ".2f"), "moeda": l["moeda"]},
        "valorTotal": {"valor": format(valor_total, ".2f"), "moeda": l["moeda"]},
        "status": l["status"],
        # A compra e a SAGA nascem na mesma transação da homologação; o padrão só cobre dados antigos.
        "estadoSaga": l["estado_saga"] or "EM_ANDAMENTO",
        "snapshot": l["snapshot"],
        "versao": l["versao"],
        "_links": _links(l, papel),
    }


@router.get("/compras", tags=["compras"])
def listar_compras(
    pagina: int = Query(1, ge=1),
    tamanho: int = Query(20, ge=1, le=50),
    status: Literal["PENDENTE", "CONFIRMADA", "RECEBIDA", "CANCELADA"] | None = None,
    editalId: UUID | None = None,
    escolaId: UUID | None = None,
    produtorId: UUID | None = None,
    x_authenticated_role: str | None = Header(default=None),
):
    filtros, params = [], []
    for coluna, valor in (("c.status", status), ("c.edital_id", editalId),
                          ("c.escola_id", escolaId), ("c.produtor_id", produtorId)):
        if valor is not None:
            filtros.append(f"{coluna} = %s")
            params.append(valor)
    where = ("WHERE " + " AND ".join(filtros)) if filtros else ""

    with db.conexao() as conn:
        total = conn.execute(f"SELECT count(*) AS n FROM compra c {where}", params).fetchone()["n"]
        linhas = conn.execute(f"{CONSULTA_COMPRA} {where} ORDER BY c.id LIMIT %s OFFSET %s",
                              [*params, tamanho, (pagina - 1) * tamanho]).fetchall()

    return {
        "items": [_compra(l, x_authenticated_role) for l in linhas],
        "paginacao": {"pagina": pagina, "tamanho": tamanho, "total": total,
                      "totalPaginas": ceil(total / tamanho)},
    }


@router.get("/compras/{id}", tags=["compras"])
def obter_compra(id: UUID, x_authenticated_role: str | None = Header(default=None)):
    with db.conexao() as conn:
        linha = conn.execute(f"{CONSULTA_COMPRA} WHERE c.id = %s", (id,)).fetchone()
    if linha is None:
        raise ErroApi(404, "COMPRA_NAO_ENCONTRADA", "Compra não encontrada.")
    return _compra(linha, x_authenticated_role)


@router.get("/compras/{id}/acompanhamento", tags=["compras"])
def obter_acompanhamento(id: UUID, request: Request):
    """Lado de LEITURA do CQRS: uma consulta à projeção acompanhamento_compra (C-05).

    A existência da compra é conferida no modelo de escrita antes de ler a projeção, como
    pede o contrato. Compra que existe mas ainda não foi projetada (o evento CompraCriada
    ainda está a caminho) responde 503 com Retry-After, e não 404.
    """
    with db.conexao() as conn:
        if conn.execute("SELECT 1 FROM compra WHERE id = %s", (id,)).fetchone() is None:
            raise ErroApi(404, "COMPRA_NAO_ENCONTRADA", "Compra não encontrada.")
        a = conn.execute("SELECT * FROM acompanhamento_compra WHERE compra_id = %s", (id,)).fetchone()
    if a is None:
        resposta = resposta_erro(request, 503, "PROJECAO_PENDENTE",
                                 "O acompanhamento desta compra ainda está sendo atualizado. Tente de novo em instantes.")
        resposta.headers["Retry-After"] = "2"
        return resposta
    corpo = {
        "compraId": str(a["compra_id"]), "editalId": str(a["edital_id"]), "editalTitulo": a["edital_titulo"],
        "produtorId": str(a["produtor_id"]), "produtorNome": a["produtor_nome"],
        "escolaId": str(a["escola_id"]), "escolaNome": a["escola_nome"], "produto": a["produto"],
        "quantidade": {"valor": format(a["quantidade"], ".2f"), "unidade": a["unidade"]},
        "status": a["status"], "etapaSaga": a["etapa_saga"],
        "pagamento": {"status": a["pagamento_status"]},
        "updatedAt": a["updated_at"].isoformat(), "versao": a["versao"],
    }
    if a["entrega_status"]:  # o contrato omite a entrega até haver agendamento
        corpo["entrega"] = {"status": a["entrega_status"]}
        if a["entrega_id"]:
            corpo["entrega"]["id"] = str(a["entrega_id"])
        if a["entrega_data"]:
            corpo["entrega"]["data"] = a["entrega_data"].isoformat()
    return corpo


@router.get("/propostas", tags=["propostas"])
def listar_propostas(
    pagina: int = Query(1, ge=1),
    tamanho: int = Query(20, ge=1, le=50),
    editalId: UUID | None = None,
    status: Literal["ENVIADA", "ALOCADA", "RETIRADA", "REJEITADA"] | None = None,
    produtorId: UUID | None = None,
):
    filtros, params = [], []
    for coluna, valor in (("edital_id", editalId), ("status", status), ("produtor_id", produtorId)):
        if valor is not None:
            filtros.append(f"{coluna} = %s")
            params.append(valor)
    where = ("WHERE " + " AND ".join(filtros)) if filtros else ""

    with db.conexao() as conn:
        total = conn.execute(f"SELECT count(*) AS n FROM proposta {where}", params).fetchone()["n"]
        linhas = conn.execute(
            f"SELECT * FROM proposta {where} ORDER BY id LIMIT %s OFFSET %s",
            [*params, tamanho, (pagina - 1) * tamanho],
        ).fetchall()

    return {
        "items": [_proposta(l) for l in linhas],
        "paginacao": {"pagina": pagina, "tamanho": tamanho, "total": total,
                      "totalPaginas": ceil(total / tamanho)},
    }
