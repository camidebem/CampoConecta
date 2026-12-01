"""Consultas de Compras (contrato da Parte 2).

GET /propostas   lista paginada, filtros editalId, status e produtorId

O escopo por papel (produtor: só as suas; gestor: só as da sua prefeitura) é aplicado pelo BFF,
que repassa o vínculo autenticado nos filtros: produtorId para o produtor e editalId dos editais
da prefeitura para o gestor. O filtro vale sobre o modelo de escrita (tabela proposta), nunca
sobre a projeção de leitura, como exige o contrato.
"""

from math import ceil
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query

from . import db
from .rotas import _proposta

router = APIRouter(tags=["propostas"])


@router.get("/propostas")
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
