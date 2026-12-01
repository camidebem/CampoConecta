"""Consulta e ajuste de capacidade logística (contrato da Parte 2):

GET   /capacidades        lista paginada, filtros escolaId, inicioDesde e inicioAte
PATCH /capacidades/{id}   ajusta o limite em kg (escola e janela são imutáveis)

A restrição por papel (gestor vê só as escolas da própria prefeitura) é aplicada
pelo BFF, que conhece a prefeitura autenticada e as escolas dela.
"""

from datetime import datetime
from decimal import Decimal
from math import ceil
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request

from . import db, idempotencia
from .erros import ErroApi
from .idempotencia import Resultado
from .modelos import CapacidadeAjuste
from .rotas import _capacidade

router = APIRouter(tags=["capacidades"])


def _exigir_fuso(valor: datetime | None, campo: str) -> None:
    if valor is not None and valor.tzinfo is None:
        raise ErroApi(400, "REQUISICAO_INVALIDA", "Dados da requisição inválidos.",
                      [{"campo": campo, "motivo": "informe a data com fuso horário"}])


@router.get("/capacidades")
def listar_capacidades(
    pagina: int = Query(1, ge=1),
    tamanho: int = Query(20, ge=1, le=50),
    escolaId: UUID | None = None,
    inicioDesde: datetime | None = None,
    inicioAte: datetime | None = None,
):
    _exigir_fuso(inicioDesde, "inicioDesde")
    _exigir_fuso(inicioAte, "inicioAte")
    if inicioDesde and inicioAte and inicioDesde > inicioAte:
        raise ErroApi(400, "REQUISICAO_INVALIDA", "Dados da requisição inválidos.",
                      [{"campo": "inicioDesde", "motivo": "deve ser anterior ou igual a inicioAte"}])

    filtros, params = [], []
    if escolaId:
        filtros.append("escola_id = %s")
        params.append(escolaId)
    if inicioDesde:
        filtros.append("janela_inicio >= %s")
        params.append(inicioDesde)
    if inicioAte:
        filtros.append("janela_inicio <= %s")
        params.append(inicioAte)
    where = ("WHERE " + " AND ".join(filtros)) if filtros else ""

    with db.conexao() as conn:
        total = conn.execute(f"SELECT count(*) AS n FROM capacidade_logistica {where}", params).fetchone()["n"]
        linhas = conn.execute(
            f"SELECT * FROM capacidade_logistica {where} ORDER BY id LIMIT %s OFFSET %s",
            [*params, tamanho, (pagina - 1) * tamanho],
        ).fetchall()

    return {
        "items": [_capacidade(l) for l in linhas],
        "paginacao": {"pagina": pagina, "tamanho": tamanho, "total": total,
                      "totalPaginas": ceil(total / tamanho)},
    }


@router.patch("/capacidades/{id}")
def ajustar_capacidade(id: UUID, dados: CapacidadeAjuste, request: Request,
                       idempotency_key: UUID = Header(alias="Idempotency-Key")):
    def acao(conn):
        # FOR UPDATE: o ajuste e uma reserva da SAGA na mesma capacidade ficam em fila.
        cap = conn.execute("SELECT * FROM capacidade_logistica WHERE id = %s FOR UPDATE", (id,)).fetchone()
        if cap is None:
            raise ErroApi(404, "CAPACIDADE_NAO_ENCONTRADA", "Capacidade não encontrada.")
        if cap["versao"] != dados.versao:
            raise ErroApi(409, "VERSAO_DESATUALIZADA",
                          "A capacidade foi alterada desde a última leitura. Recarregue e tente novamente.",
                          [{"campo": "versao", "motivo": f"versão atual é {cap['versao']}"}])
        nova = Decimal(dados.capacidadeKg)
        if nova < cap["reservado_kg"]:
            raise ErroApi(409, "CAPACIDADE_ABAIXO_DO_RESERVADO",
                          "O novo limite é menor que o já reservado para entregas.",
                          [{"campo": "capacidadeKg",
                            "motivo": f"já há {format(cap['reservado_kg'], '.2f')} kg reservados"}])
        atualizado = conn.execute(
            "UPDATE capacidade_logistica SET capacidade_kg = %s, versao = versao + 1 WHERE id = %s RETURNING *",
            (nova, id),
        ).fetchone()
        return Resultado(200, _capacidade(atualizado))

    return idempotencia.executar(request, idempotency_key, dados.model_dump(mode="json"), acao)
