"""Participante da SAGA em Ofertas: ReservarOferta e LiberarOferta (J-06)."""

import uuid
from decimal import Decimal
from typing import Any

from . import outbox
from .mensageria import Consumidor, ErroPermanente

FILA_COMANDOS = "ofertas.comandos"


def _emitir_rejeicao(
    conn,
    *,
    compra_id: uuid.UUID,
    oferta_id: uuid.UUID,
    aggregate_version: int,
    envelope: dict[str, Any],
    codigo: str,
    mensagem: str,
) -> None:
    outbox.registrar_evento(
        conn,
        servico_emissor="ofertas",
        tipo="ReservaOfertaRejeitada",
        aggregate_id=oferta_id,
        aggregate_version=aggregate_version,
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        saga_id=envelope.get("sagaId"),
        operation_id=envelope.get("operationId"),
        payload={
            "compraId": str(compra_id),
            "ofertaId": str(oferta_id),
            "motivo": {"code": codigo, "message": mensagem},
        },
    )


def tratar_reservar_oferta(conn, envelope: dict[str, Any]) -> None:
    payload = envelope["payload"]
    try:
        compra_id = uuid.UUID(str(payload["compraId"]))
        oferta_id = uuid.UUID(str(payload["ofertaId"]))
        qtd_obj = payload["quantidade"]
        qtd = Decimal(str(qtd_obj["valor"]))
        unidade = str(qtd_obj["unidade"])
        operation_id = uuid.UUID(str(envelope["operationId"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ErroPermanente(f"Payload inválido em ReservarOferta: {exc}") from exc

    cancelada = conn.execute(
        "SELECT 1 FROM operacao_cancelada WHERE compra_id = %s AND operation_id = %s",
        (compra_id, operation_id),
    ).fetchone()
    if cancelada is not None:
        _emitir_rejeicao(
            conn,
            compra_id=compra_id,
            oferta_id=oferta_id,
            aggregate_version=1,
            envelope=envelope,
            codigo="OPERACAO_CANCELADA",
            mensagem="A operação foi cancelada antes da execução.",
        )
        return

    existente = conn.execute(
        "SELECT r.*, o.unidade, o.versao FROM reserva_oferta r"
        " JOIN oferta o ON o.id = r.oferta_id"
        " WHERE r.compra_id = %s AND r.operation_id = %s",
        (compra_id, operation_id),
    ).fetchone()
    if existente is not None:
        outbox.registrar_evento(
            conn,
            servico_emissor="ofertas",
            tipo="OfertaReservada",
            aggregate_id=oferta_id,
            aggregate_version=existente["versao"],
            correlation_id=envelope["correlationId"],
            causation_id=envelope["messageId"],
            saga_id=envelope.get("sagaId"),
            operation_id=operation_id,
            payload={
                "compraId": str(compra_id),
                "ofertaId": str(oferta_id),
                "reservaOfertaId": str(existente["id"]),
                "quantidade": {"valor": format(existente["quantidade"], ".2f"), "unidade": existente["unidade"]},
            },
        )
        return

    oferta = conn.execute("SELECT * FROM oferta WHERE id = %s", (oferta_id,)).fetchone()
    if oferta is None or not oferta["ativa"] or oferta["unidade"] != unidade:
        _emitir_rejeicao(
            conn,
            compra_id=compra_id,
            oferta_id=oferta_id,
            aggregate_version=oferta["versao"] if oferta else 1,
            envelope=envelope,
            codigo="OFERTA_INATIVA",
            mensagem="Oferta inativa ou incompatível com a unidade solicitada.",
        )
        return

    atualizada = conn.execute(
        "UPDATE oferta SET quantidade_disponivel = quantidade_disponivel - %s, versao = versao + 1"
        " WHERE id = %s AND ativa AND quantidade_disponivel >= %s RETURNING *",
        (qtd, oferta_id, qtd),
    ).fetchone()
    if atualizada is None:
        _emitir_rejeicao(
            conn,
            compra_id=compra_id,
            oferta_id=oferta_id,
            aggregate_version=oferta["versao"],
            envelope=envelope,
            codigo="OFERTA_INSUFICIENTE",
            mensagem=f"Quantidade disponível na oferta é menor que {format(qtd, '.2f')} {unidade}.",
        )
        return

    reserva_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO reserva_oferta (id, oferta_id, compra_id, operation_id, quantidade)"
        " VALUES (%s, %s, %s, %s, %s)",
        (reserva_id, oferta_id, compra_id, operation_id, qtd),
    )
    outbox.registrar_evento(
        conn,
        servico_emissor="ofertas",
        tipo="OfertaReservada",
        aggregate_id=oferta_id,
        aggregate_version=atualizada["versao"],
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        saga_id=envelope.get("sagaId"),
        operation_id=operation_id,
        payload={
            "compraId": str(compra_id),
            "ofertaId": str(oferta_id),
            "reservaOfertaId": str(reserva_id),
            "quantidade": {"valor": format(qtd, ".2f"), "unidade": unidade},
        },
    )


def tratar_liberar_oferta(conn, envelope: dict[str, Any]) -> None:
    payload = envelope["payload"]
    try:
        compra_id = uuid.UUID(str(payload["compraId"]))
        oferta_id = uuid.UUID(str(payload["ofertaId"]))
        operacao_original_id = uuid.UUID(str(payload["operacaoOriginalId"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ErroPermanente(f"Payload inválido em LiberarOferta: {exc}") from exc

    reserva = conn.execute(
        "SELECT * FROM reserva_oferta WHERE compra_id = %s AND operation_id = %s FOR UPDATE",
        (compra_id, operacao_original_id),
    ).fetchone()

    if reserva is None:
        conn.execute(
            "INSERT INTO operacao_cancelada (compra_id, operation_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (compra_id, operacao_original_id),
        )
        resultado, versao = "SEM_EFEITO", 1
    elif reserva["status"] == "ATIVA":
        oferta = conn.execute(
            "UPDATE oferta SET quantidade_disponivel = quantidade_disponivel + %s, versao = versao + 1"
            " WHERE id = %s RETURNING versao",
            (reserva["quantidade"], reserva["oferta_id"]),
        ).fetchone()
        conn.execute(
            "UPDATE reserva_oferta SET status = 'LIBERADA', liberado_em = now() WHERE id = %s",
            (reserva["id"],),
        )
        resultado = "DESFEITO"
        versao = oferta["versao"] if oferta else 1
    else:
        oferta = conn.execute(
            "SELECT versao FROM oferta WHERE id = %s",
            (reserva["oferta_id"],),
        ).fetchone()
        resultado = "DESFEITO"
        versao = oferta["versao"] if oferta else 1

    outbox.registrar_evento(
        conn,
        servico_emissor="ofertas",
        tipo="OfertaLiberada",
        aggregate_id=oferta_id,
        aggregate_version=versao,
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        saga_id=envelope.get("sagaId"),
        operation_id=envelope.get("operationId"),
        payload={
            "compraId": str(compra_id),
            "ofertaId": str(oferta_id),
            "resultado": resultado,
        },
    )


def criar_consumidor(rabbitmq_url: str) -> Consumidor:
    consumidor = Consumidor(
        rabbitmq_url=rabbitmq_url,
        fila=FILA_COMANDOS,
        bindings=[
            (outbox.EXCHANGE_COMANDOS, "ofertas.ReservarOferta"),
            (outbox.EXCHANGE_COMANDOS, "ofertas.LiberarOferta"),
        ],
    )
    consumidor.registrar("ReservarOferta", tratar_reservar_oferta)
    consumidor.registrar("LiberarOferta", tratar_liberar_oferta)
    return consumidor
