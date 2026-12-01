"""Consulta de entregas (contrato da Parte 2).

GET /entregas        lista paginada, filtros status, escolaId, compraId, produtorId, inicioDesde e inicioAte
GET /entregas/{id}

Entregas são criadas pelo agendamento da SAGA e atualizadas pelo recebimento.
As regras por papel (gestor: escolas da prefeitura; escola: a própria; produtor: as dele)
são aplicadas pelos BFFs, que repassam o vínculo autenticado nos filtros.
"""

from datetime import datetime
from math import ceil
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query

from . import db
from .erros import ErroApi

router = APIRouter(tags=["entregas"])


def _entrega(l: dict) -> dict:
    corpo = {
        "id": str(l["id"]),
        "compraId": str(l["compra_id"]),
        "escolaId": str(l["escola_id"]),
        "produtorId": str(l["produtor_id"]),
        "agendamentoId": str(l["agendamento_id"]),
        "janela": {"inicio": l["janela_inicio"].isoformat(), "fim": l["janela_fim"].isoformat()},
        "status": l["status"],
    }
    # Campos opcionais do contrato: só aparecem depois do recebimento.
    if l["recebido_em"] is not None:
        corpo["recebidoEm"] = l["recebido_em"].isoformat()
    if l["recebido_por"] is not None:
        corpo["recebidoPor"] = str(l["recebido_por"])
    return corpo


def _exigir_fuso(valor: datetime | None, campo: str) -> None:
    if valor is not None and valor.tzinfo is None:
        raise ErroApi(400, "REQUISICAO_INVALIDA", "Dados da requisição inválidos.",
                      [{"campo": campo, "motivo": "informe a data com fuso horário"}])


@router.get("/entregas")
def listar_entregas(
    pagina: int = Query(1, ge=1),
    tamanho: int = Query(20, ge=1, le=50),
    status: Literal["AGENDADA", "RECEBIDA", "CANCELADA"] | None = None,
    escolaId: UUID | None = None,
    compraId: UUID | None = None,
    produtorId: UUID | None = None,
    inicioDesde: datetime | None = None,
    inicioAte: datetime | None = None,
):
    _exigir_fuso(inicioDesde, "inicioDesde")
    _exigir_fuso(inicioAte, "inicioAte")
    if inicioDesde and inicioAte and inicioDesde > inicioAte:
        raise ErroApi(400, "REQUISICAO_INVALIDA", "Dados da requisição inválidos.",
                      [{"campo": "inicioDesde", "motivo": "deve ser anterior ou igual a inicioAte"}])

    filtros, params = [], []
    for coluna, valor in (("status", status), ("escola_id", escolaId),
                          ("compra_id", compraId), ("produtor_id", produtorId)):
        if valor is not None:
            filtros.append(f"{coluna} = %s")
            params.append(valor)
    if inicioDesde:
        filtros.append("janela_inicio >= %s")
        params.append(inicioDesde)
    if inicioAte:
        filtros.append("janela_inicio <= %s")
        params.append(inicioAte)
    where = ("WHERE " + " AND ".join(filtros)) if filtros else ""

    with db.conexao() as conn:
        total = conn.execute(f"SELECT count(*) AS n FROM entrega {where}", params).fetchone()["n"]
        linhas = conn.execute(
            f"SELECT * FROM entrega {where} ORDER BY id LIMIT %s OFFSET %s",
            [*params, tamanho, (pagina - 1) * tamanho],
        ).fetchall()

    return {
        "items": [_entrega(l) for l in linhas],
        "paginacao": {"pagina": pagina, "tamanho": tamanho, "total": total,
                      "totalPaginas": ceil(total / tamanho)},
    }


@router.get("/entregas/{id}")
def obter_entrega(id: UUID):
    with db.conexao() as conn:
        linha = conn.execute("SELECT * FROM entrega WHERE id = %s", (id,)).fetchone()
    if linha is None:
        raise ErroApi(404, "ENTREGA_NAO_ENCONTRADA", "Entrega não encontrada.")
    return _entrega(linha)
