"""Consulta de reserva de produção (contrato da Parte 2).

GET /reservas/{id}

Reservas só são criadas e liberadas pelos comandos internos da SAGA
(ReservarOferta / LiberarOferta); não existe POST público de reserva.
A regra "só o produtor dono da oferta vê a reserva" é aplicada pelo BFF produtor.
"""

from uuid import UUID

from fastapi import APIRouter

from . import db
from .erros import ErroApi

router = APIRouter(tags=["reservas"])


def _reserva(l: dict) -> dict:
    return {
        "id": str(l["id"]),
        "ofertaId": str(l["oferta_id"]),
        "compraId": str(l["compra_id"]),
        # A unidade é a da oferta: uma reserva nunca muda de unidade.
        "quantidade": {"valor": format(l["quantidade"], ".2f"), "unidade": l["unidade"]},
        "status": l["status"],
        "criadoEm": l["criado_em"].isoformat(),
    }


@router.get("/reservas/{id}")
def obter_reserva(id: UUID):
    with db.conexao() as conn:
        linha = conn.execute(
            "SELECT r.*, o.unidade FROM reserva_oferta r JOIN oferta o ON o.id = r.oferta_id WHERE r.id = %s",
            (id,),
        ).fetchone()
    if linha is None:
        raise ErroApi(404, "RESERVA_NAO_ENCONTRADA", "Reserva não encontrada.")
    return _reserva(linha)
