"""Participante da SAGA em Editais: AlocarDemanda e LiberarDemanda (J-06)."""

import uuid
from decimal import Decimal
from typing import Any

from . import outbox
from .mensageria import Consumidor, ErroPermanente

FILA_COMANDOS = "editais.comandos"


def _emitir_rejeicao(
    conn,
    *,
    compra_id: uuid.UUID,
    item_edital_id: uuid.UUID,
    aggregate_version: int,
    envelope: dict[str, Any],
    codigo: str,
    mensagem: str,
) -> None:
    outbox.registrar_evento(
        conn,
        servico_emissor="editais",
        tipo="AlocacaoDemandaRejeitada",
        aggregate_id=item_edital_id,
        aggregate_version=aggregate_version,
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        saga_id=envelope.get("sagaId"),
        operation_id=envelope.get("operationId"),
        payload={
            "compraId": str(compra_id),
            "itemEditalId": str(item_edital_id),
            "motivo": {"code": codigo, "message": mensagem},
        },
    )


def tratar_alocar_demanda(conn, envelope: dict[str, Any]) -> None:
    payload = envelope["payload"]
    try:
        compra_id = uuid.UUID(str(payload["compraId"]))
        edital_id = uuid.UUID(str(payload["editalId"]))
        item_edital_id = uuid.UUID(str(payload["itemEditalId"]))
        qtd_obj = payload["quantidade"]
        qtd = Decimal(str(qtd_obj["valor"]))
        unidade = str(qtd_obj["unidade"])
        operation_id = uuid.UUID(str(envelope["operationId"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ErroPermanente(f"Payload inválido em AlocarDemanda: {exc}") from exc

    cancelada = conn.execute(
        "SELECT 1 FROM operacao_cancelada WHERE compra_id = %s AND operation_id = %s",
        (compra_id, operation_id),
    ).fetchone()
    if cancelada is not None:
        _emitir_rejeicao(
            conn,
            compra_id=compra_id,
            item_edital_id=item_edital_id,
            aggregate_version=1,
            envelope=envelope,
            codigo="OPERACAO_CANCELADA",
            mensagem="A operação foi cancelada antes da execução.",
        )
        return

    existente = conn.execute(
        "SELECT a.*, i.unidade, i.versao FROM alocacao_demanda a"
        " JOIN item_edital i ON i.id = a.item_edital_id"
        " WHERE a.compra_id = %s AND a.operation_id = %s",
        (compra_id, operation_id),
    ).fetchone()
    if existente is not None:
        outbox.registrar_evento(
            conn,
            servico_emissor="editais",
            tipo="DemandaAlocada",
            aggregate_id=existente["item_edital_id"],
            aggregate_version=existente["versao"],
            correlation_id=envelope["correlationId"],
            causation_id=envelope["messageId"],
            saga_id=envelope.get("sagaId"),
            operation_id=operation_id,
            payload={
                "compraId": str(compra_id),
                "itemEditalId": str(existente["item_edital_id"]),
                "alocacaoDemandaId": str(existente["id"]),
                "quantidade": {"valor": format(existente["quantidade"], ".2f"), "unidade": existente["unidade"]},
            },
        )
        return

    item = conn.execute(
        "SELECT i.id, i.unidade, i.versao, e.status AS edital_status"
        " FROM item_edital i JOIN edital e ON e.id = i.edital_id"
        " WHERE i.id = %s AND i.edital_id = %s",
        (item_edital_id, edital_id),
    ).fetchone()
    if item is None or item["edital_status"] != "PUBLICADO" or item["unidade"] != unidade:
        _emitir_rejeicao(
            conn,
            compra_id=compra_id,
            item_edital_id=item_edital_id,
            aggregate_version=item["versao"] if item else 1,
            envelope=envelope,
            codigo="EDITAL_INDISPONIVEL",
            mensagem="Edital não está publicado ou item é incompatível.",
        )
        return

    atualizado = conn.execute(
        "UPDATE item_edital SET saldo = saldo - %s, versao = versao + 1"
        " WHERE id = %s AND saldo >= %s RETURNING *",
        (qtd, item_edital_id, qtd),
    ).fetchone()
    if atualizado is None:
        _emitir_rejeicao(
            conn,
            compra_id=compra_id,
            item_edital_id=item_edital_id,
            aggregate_version=item["versao"],
            envelope=envelope,
            codigo="SALDO_INSUFICIENTE",
            mensagem=f"Saldo insuficiente no item do edital para alocar {format(qtd, '.2f')} {unidade}.",
        )
        return

    alocacao_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO alocacao_demanda (id, item_edital_id, compra_id, operation_id, quantidade)"
        " VALUES (%s, %s, %s, %s, %s)",
        (alocacao_id, item_edital_id, compra_id, operation_id, qtd),
    )
    outbox.registrar_evento(
        conn,
        servico_emissor="editais",
        tipo="DemandaAlocada",
        aggregate_id=item_edital_id,
        aggregate_version=atualizado["versao"],
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        saga_id=envelope.get("sagaId"),
        operation_id=operation_id,
        payload={
            "compraId": str(compra_id),
            "itemEditalId": str(item_edital_id),
            "alocacaoDemandaId": str(alocacao_id),
            "quantidade": {"valor": format(qtd, ".2f"), "unidade": unidade},
        },
    )


def tratar_liberar_demanda(conn, envelope: dict[str, Any]) -> None:
    payload = envelope["payload"]
    try:
        compra_id = uuid.UUID(str(payload["compraId"]))
        item_edital_id = uuid.UUID(str(payload["itemEditalId"]))
        operacao_original_id = uuid.UUID(str(payload["operacaoOriginalId"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ErroPermanente(f"Payload inválido em LiberarDemanda: {exc}") from exc

    alocacao = conn.execute(
        "SELECT * FROM alocacao_demanda WHERE compra_id = %s AND operation_id = %s FOR UPDATE",
        (compra_id, operacao_original_id),
    ).fetchone()

    if alocacao is None:
        conn.execute(
            "INSERT INTO operacao_cancelada (compra_id, operation_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (compra_id, operacao_original_id),
        )
        resultado, versao = "SEM_EFEITO", 1
    elif alocacao["status"] == "ATIVA":
        item = conn.execute(
            "UPDATE item_edital SET saldo = saldo + %s, versao = versao + 1"
            " WHERE id = %s RETURNING versao",
            (alocacao["quantidade"], alocacao["item_edital_id"]),
        ).fetchone()
        conn.execute(
            "UPDATE alocacao_demanda SET status = 'LIBERADA', liberado_em = now() WHERE id = %s",
            (alocacao["id"],),
        )
        resultado = "DESFEITO"
        versao = item["versao"] if item else 1
    else:
        item = conn.execute(
            "SELECT versao FROM item_edital WHERE id = %s",
            (alocacao["item_edital_id"],),
        ).fetchone()
        resultado = "DESFEITO"
        versao = item["versao"] if item else 1

    outbox.registrar_evento(
        conn,
        servico_emissor="editais",
        tipo="DemandaLiberada",
        aggregate_id=item_edital_id,
        aggregate_version=versao,
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        saga_id=envelope.get("sagaId"),
        operation_id=envelope.get("operationId"),
        payload={
            "compraId": str(compra_id),
            "itemEditalId": str(item_edital_id),
            "resultado": resultado,
        },
    )


def criar_consumidor(rabbitmq_url: str) -> Consumidor:
    consumidor = Consumidor(
        rabbitmq_url=rabbitmq_url,
        fila=FILA_COMANDOS,
        bindings=[
            (outbox.EXCHANGE_COMANDOS, "editais.AlocarDemanda"),
            (outbox.EXCHANGE_COMANDOS, "editais.LiberarDemanda"),
        ],
    )
    consumidor.registrar("AlocarDemanda", tratar_alocar_demanda)
    consumidor.registrar("LiberarDemanda", tratar_liberar_demanda)
    return consumidor
