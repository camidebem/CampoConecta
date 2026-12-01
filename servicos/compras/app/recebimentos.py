"""Consumidor de recebimentos em Compras: EntregaRecebida -> RECEBIDA + liberação única (J-10)."""

import uuid
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import outbox
from .mensageria import Consumidor, ErroPermanente, ErroTransitorio

FILA_RECEBIMENTOS = "compras.recebimentos"


def tratar_entrega_recebida(conn, envelope: dict[str, Any]) -> None:
    payload = envelope["payload"]
    try:
        compra_id = uuid.UUID(str(payload["compraId"]))
        entrega_id = uuid.UUID(str(payload["entregaId"]))
        recebido_em = str(payload["recebidoEm"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ErroPermanente(f"Payload inválido em EntregaRecebida: {exc}") from exc

    compra = conn.execute("SELECT * FROM compra WHERE id = %s FOR UPDATE", (compra_id,)).fetchone()
    if compra is None:
        raise ErroPermanente(f"Compra não encontrada para EntregaRecebida: {compra_id}")

    if compra["status"] == "PENDENTE":
        raise ErroTransitorio("Compra ainda PENDENTE; aguardando conclusão da SAGA.")

    if compra["status"] == "CANCELADA":
        raise ErroPermanente(f"Compra {compra_id} está CANCELADA; recebimento inválido.")

    if compra["status"] == "RECEBIDA":
        return

    valor_total = (Decimal(compra["quantidade"]) * Decimal(compra["preco_unitario"])).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    agora = datetime.now(timezone.utc)
    lib_id = uuid.uuid4()

    v1 = int(
        conn.execute(
            "UPDATE compra SET status = 'RECEBIDA', versao = versao + 1, atualizado_em = now()"
            " WHERE id = %s RETURNING versao",
            (compra_id,),
        ).fetchone()["versao"]
    )

    liberacao = conn.execute(
        "INSERT INTO liberacao_pagamento (id, compra_id, valor, moeda, liberado_em)"
        " VALUES (%s, %s, %s, %s, %s)"
        " ON CONFLICT (compra_id) DO NOTHING RETURNING *",
        (lib_id, compra_id, valor_total, compra["moeda"], agora),
    ).fetchone()

    outbox.registrar_evento(
        conn,
        servico_emissor="compras",
        tipo="CompraRecebida",
        aggregate_id=compra_id,
        aggregate_version=v1,
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        payload={
            "compraId": str(compra_id),
            "entregaId": str(entrega_id),
            "recebidoEm": recebido_em,
        },
    )

    if liberacao is not None:
        v2 = int(
            conn.execute(
                "UPDATE compra SET versao = versao + 1, atualizado_em = now()"
                " WHERE id = %s RETURNING versao",
                (compra_id,),
            ).fetchone()["versao"]
        )
        outbox.registrar_evento(
            conn,
            servico_emissor="compras",
            tipo="LiberacaoPagamentoRegistrada",
            aggregate_id=compra_id,
            aggregate_version=v2,
            correlation_id=envelope["correlationId"],
            causation_id=envelope["messageId"],
            payload={
                "compraId": str(compra_id),
                "liberacaoPagamentoId": str(liberacao["id"]),
                "valor": {"valor": format(liberacao["valor"], ".2f"), "moeda": liberacao["moeda"]},
                "liberadoEm": liberacao["liberado_em"].isoformat(),
            },
        )


def criar_consumidor(rabbitmq_url: str) -> Consumidor:
    consumidor = Consumidor(
        rabbitmq_url=rabbitmq_url,
        fila=FILA_RECEBIMENTOS,
        bindings=[(outbox.EXCHANGE_EVENTOS, "entregas.EntregaRecebida")],
    )
    consumidor.registrar("EntregaRecebida", tratar_entrega_recebida)
    return consumidor
