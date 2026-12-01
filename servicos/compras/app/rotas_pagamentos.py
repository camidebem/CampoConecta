"""Consulta de liberação de pagamento em Compras (J-10)."""

from uuid import UUID

from fastapi import APIRouter

from . import db
from .erros import ErroApi

router = APIRouter(tags=["compras"])


@router.get("/compras/{id}/liberacao-pagamento")
def obter_liberacao_pagamento(id: UUID):
    with db.conexao() as conn:
        compra = conn.execute("SELECT id FROM compra WHERE id = %s", (id,)).fetchone()
        if compra is None:
            raise ErroApi(404, "COMPRA_NAO_ENCONTRADA", "Compra não encontrada.")
        lib = conn.execute("SELECT * FROM liberacao_pagamento WHERE compra_id = %s", (id,)).fetchone()
    if lib is None:
        raise ErroApi(
            404,
            "LIBERACAO_NAO_REGISTRADA",
            "Liberação de pagamento ainda não foi registrada para esta compra.",
        )
    return {
        "id": str(lib["id"]),
        "compraId": str(lib["compra_id"]),
        "valor": {"valor": format(lib["valor"], ".2f"), "moeda": lib["moeda"]},
        "liberadoEm": lib["liberado_em"].isoformat(),
    }
