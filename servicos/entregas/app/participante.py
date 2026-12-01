"""Participante da SAGA em Entregas: AgendarEntrega e CancelarAgendamento (J-06)."""

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from . import outbox
from .mensageria import Consumidor, ErroPermanente

FILA_COMANDOS = "entregas.comandos"


def _emitir_rejeicao(
    conn,
    *,
    compra_id: uuid.UUID,
    aggregate_version: int,
    envelope: dict[str, Any],
    codigo: str,
    mensagem: str,
) -> None:
    outbox.registrar_evento(
        conn,
        servico_emissor="entregas",
        tipo="AgendamentoRejeitado",
        aggregate_id=compra_id,
        aggregate_version=aggregate_version,
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        saga_id=envelope.get("sagaId"),
        operation_id=envelope.get("operationId"),
        payload={
            "compraId": str(compra_id),
            "motivo": {"code": codigo, "message": mensagem},
        },
    )


def _parse_data_janela(valor: str, fim_do_dia: bool = False) -> datetime:
    if len(valor) == 10:
        hora = "23:59:59+00:00" if fim_do_dia else "00:00:00+00:00"
        return datetime.fromisoformat(f"{valor}T{hora}")
    dt = datetime.fromisoformat(valor)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def tratar_agendar_entrega(conn, envelope: dict[str, Any]) -> None:
    payload = envelope["payload"]
    try:
        compra_id = uuid.UUID(str(payload["compraId"]))
        escola_id = uuid.UUID(str(payload["escolaId"]))
        produtor_id = uuid.UUID(str(payload["produtorId"]))
        qtd_obj = payload["quantidade"]
        qtd = Decimal(str(qtd_obj["valor"]))
        unidade = str(qtd_obj["unidade"])
        janela = payload["janelaEntrega"]
        inicio = _parse_data_janela(str(janela["inicio"]), fim_do_dia=False)
        fim = _parse_data_janela(str(janela["fim"]), fim_do_dia=True)
        operation_id = uuid.UUID(str(envelope["operationId"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ErroPermanente(f"Payload inválido em AgendarEntrega: {exc}") from exc

    cancelada = conn.execute(
        "SELECT 1 FROM operacao_cancelada WHERE compra_id = %s AND operation_id = %s",
        (compra_id, operation_id),
    ).fetchone()
    if cancelada is not None:
        _emitir_rejeicao(
            conn,
            compra_id=compra_id,
            aggregate_version=1,
            envelope=envelope,
            codigo="OPERACAO_CANCELADA",
            mensagem="A operação foi cancelada antes da execução.",
        )
        return

    existente = conn.execute(
        "SELECT a.id AS agendamento_id, e.id AS entrega_id, a.janela_inicio, c.versao"
        " FROM agendamento a"
        " JOIN entrega e ON e.agendamento_id = a.id"
        " JOIN capacidade_logistica c ON c.id = a.capacidade_id"
        " WHERE a.compra_id = %s AND a.operation_id = %s",
        (compra_id, operation_id),
    ).fetchone()
    if existente is not None:
        outbox.registrar_evento(
            conn,
            servico_emissor="entregas",
            tipo="EntregaAgendada",
            aggregate_id=existente["entrega_id"],
            aggregate_version=existente["versao"],
            correlation_id=envelope["correlationId"],
            causation_id=envelope["messageId"],
            saga_id=envelope.get("sagaId"),
            operation_id=operation_id,
            payload={
                "compraId": str(compra_id),
                "entregaId": str(existente["entrega_id"]),
                "agendamentoId": str(existente["agendamento_id"]),
                "dataEntrega": existente["janela_inicio"].date().isoformat(),
            },
        )
        return

    if unidade.lower() != "kg":
        _emitir_rejeicao(
            conn,
            compra_id=compra_id,
            aggregate_version=1,
            envelope=envelope,
            codigo="CAPACIDADE_INDISPONIVEL",
            mensagem=f"Capacidade logística controla apenas kg (recebido: {unidade}).",
        )
        return

    candidatas = conn.execute(
        "SELECT id FROM capacidade_logistica"
        " WHERE escola_id = %s"
        "   AND janela_fim > %s AND janela_inicio < %s"
        "   AND (capacidade_kg - reservado_kg) >= %s"
        " ORDER BY janela_inicio ASC, id ASC",
        (escola_id, inicio, fim, qtd),
    ).fetchall()

    reservada = None
    for cand in candidatas:
        reservada = conn.execute(
            "UPDATE capacidade_logistica"
            " SET reservado_kg = reservado_kg + %s, versao = versao + 1"
            " WHERE id = %s AND (capacidade_kg - reservado_kg) >= %s"
            " RETURNING *",
            (qtd, cand["id"], qtd),
        ).fetchone()
        if reservada is not None:
            break

    if reservada is None:
        _emitir_rejeicao(
            conn,
            compra_id=compra_id,
            aggregate_version=1,
            envelope=envelope,
            codigo="CAPACIDADE_INDISPONIVEL",
            mensagem=(
                f"Sem capacidade logística para {format(qtd, '.2f')} kg"
                f" na janela de {inicio.date().isoformat()} a {fim.date().isoformat()}"
            ),
        )
        return

    agendamento_id = uuid.uuid4()
    entrega_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO agendamento ("
        " id, compra_id, operation_id, capacidade_id, escola_id, janela_inicio, janela_fim, quantidade_kg"
        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            agendamento_id,
            compra_id,
            operation_id,
            reservada["id"],
            escola_id,
            reservada["janela_inicio"],
            reservada["janela_fim"],
            qtd,
        ),
    )
    conn.execute(
        "INSERT INTO entrega ("
        " id, compra_id, escola_id, produtor_id, agendamento_id, janela_inicio, janela_fim"
        ") VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            entrega_id,
            compra_id,
            escola_id,
            produtor_id,
            agendamento_id,
            reservada["janela_inicio"],
            reservada["janela_fim"],
        ),
    )
    outbox.registrar_evento(
        conn,
        servico_emissor="entregas",
        tipo="EntregaAgendada",
        aggregate_id=entrega_id,
        aggregate_version=1,
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        saga_id=envelope.get("sagaId"),
        operation_id=operation_id,
        payload={
            "compraId": str(compra_id),
            "entregaId": str(entrega_id),
            "agendamentoId": str(agendamento_id),
            "dataEntrega": reservada["janela_inicio"].date().isoformat(),
        },
    )


def tratar_cancelar_agendamento(conn, envelope: dict[str, Any]) -> None:
    payload = envelope["payload"]
    try:
        compra_id = uuid.UUID(str(payload["compraId"]))
        operacao_original_id = uuid.UUID(str(payload["operacaoOriginalId"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ErroPermanente(f"Payload inválido em CancelarAgendamento: {exc}") from exc

    agendamento = conn.execute(
        "SELECT * FROM agendamento WHERE compra_id = %s AND operation_id = %s FOR UPDATE",
        (compra_id, operacao_original_id),
    ).fetchone()

    if agendamento is None:
        conn.execute(
            "INSERT INTO operacao_cancelada (compra_id, operation_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (compra_id, operacao_original_id),
        )
        resultado, versao = "SEM_EFEITO", 1
    elif agendamento["status"] == "ATIVO":
        cap = conn.execute(
            "UPDATE capacidade_logistica SET reservado_kg = reservado_kg - %s, versao = versao + 1"
            " WHERE id = %s RETURNING versao",
            (agendamento["quantidade_kg"], agendamento["capacidade_id"]),
        ).fetchone()
        conn.execute(
            "UPDATE agendamento SET status = 'CANCELADO', cancelado_em = now() WHERE id = %s",
            (agendamento["id"],),
        )
        conn.execute(
            "UPDATE entrega SET status = 'CANCELADA' WHERE compra_id = %s AND agendamento_id = %s",
            (compra_id, agendamento["id"]),
        )
        resultado = "DESFEITO"
        versao = cap["versao"] if cap else 1
    else:
        cap = conn.execute(
            "SELECT versao FROM capacidade_logistica WHERE id = %s",
            (agendamento["capacidade_id"],),
        ).fetchone()
        resultado = "DESFEITO"
        versao = cap["versao"] if cap else 1

    outbox.registrar_evento(
        conn,
        servico_emissor="entregas",
        tipo="AgendamentoCancelado",
        aggregate_id=compra_id,
        aggregate_version=versao,
        correlation_id=envelope["correlationId"],
        causation_id=envelope["messageId"],
        saga_id=envelope.get("sagaId"),
        operation_id=envelope.get("operationId"),
        payload={
            "compraId": str(compra_id),
            "resultado": resultado,
        },
    )


def criar_consumidor(rabbitmq_url: str) -> Consumidor:
    consumidor = Consumidor(
        rabbitmq_url=rabbitmq_url,
        fila=FILA_COMANDOS,
        bindings=[
            (outbox.EXCHANGE_COMANDOS, "entregas.AgendarEntrega"),
            (outbox.EXCHANGE_COMANDOS, "entregas.CancelarAgendamento"),
        ],
    )
    consumidor.registrar("AgendarEntrega", tratar_agendar_entrega)
    consumidor.registrar("CancelarAgendamento", tratar_cancelar_agendamento)
    return consumidor
