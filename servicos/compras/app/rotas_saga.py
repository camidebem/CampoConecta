"""Homologação de planos (J-04) e linha do tempo da SAGA (J-09).

POST /planos-alocacao/{id}/homologacoes   inicia N SAGAs (202 Accepted)
GET  /compras/{id}/saga                   linha do tempo da SAGA para o painel /demo
"""

from uuid import UUID

from fastapi import APIRouter, Header, Request

from . import db, idempotencia, saga
from .erros import ErroApi, correlation_id
from .idempotencia import Resultado
from .modelos import Homologacao
from .rotas_planos import _plano_json

router = APIRouter()


@router.post("/planos-alocacao/{id}/homologacoes", status_code=202, tags=["planos-alocacao"])
def homologar_plano(
    id: UUID,
    dados: Homologacao,
    request: Request,
    idempotency_key: UUID = Header(alias="Idempotency-Key"),
):
    papel = request.headers.get("x-authenticated-role")
    inst = request.headers.get("x-authenticated-institution")
    cid = correlation_id(request)

    def acao(conn):
        plano_atualizado, itens_finais = saga.homologar_plano(
            conn,
            plano_id=id,
            versao_esperada=dados.versao,
            correlation_id=cid,
            instituicao_auth=inst,
            papel_auth=papel,
        )
        return Resultado(
            202,
            _plano_json(plano_atualizado, itens_finais),
            f"/api/v1/planos-alocacao/{id}",
        )

    return idempotencia.executar(request, idempotency_key, dados.model_dump(mode="json"), acao)


@router.get("/compras/{id}/saga", tags=["compras"])
def obter_saga_compra(id: UUID):
    with db.conexao() as conn:
        s = conn.execute("SELECT * FROM saga_compra WHERE compra_id = %s", (id,)).fetchone()
        if s is None:
            raise ErroApi(404, "COMPRA_NAO_ENCONTRADA", "Compra ou SAGA não encontrada.")
        ops = conn.execute(
            "SELECT * FROM saga_operacao WHERE saga_id = %s ORDER BY ordem ASC",
            (s["id"],),
        ).fetchall()

    return {
        "compraId": str(s["compra_id"]),
        "sagaId": str(s["id"]),
        "estado": s["estado"],
        "motivoFalha": s["motivo_falha"],
        "passos": [
            {
                "ordem": int(op["ordem"]),
                "comando": op["comando"],
                "servico": op["servico"],
                "tipo": op["tipo"],
                "estado": op["estado"],
                "atualizadoEm": op["atualizado_em"].isoformat(),
            }
            for op in ops
        ],
    }
