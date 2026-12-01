"""Outbox transacional e relay para RabbitMQ (docs/parte2/02-dados-outbox.md §7 e §9.1).

Regras garantidas:
- A mensagem é gravada na tabela `outbox` na mesma transação local do efeito de negócio.
- O relay lê lotes pendentes com `FOR UPDATE SKIP LOCKED`, publica com *publisher confirm*
  (`confirm_delivery`) e marca `PUBLICADA` somente após confirmação do broker.
- Falhas transitórias aplicam backoff exponencial (1s, 2s, 4s, 8s, 16s) com jitter de ±20%.
- Esgotadas as tentativas, a linha vai para `FALHA` com `ultimo_erro` e alerta em log,
  sem descarte silencioso.
"""

import json
import logging
import random
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pika
import psycopg
from psycopg.types.json import Jsonb

from . import db

log = logging.getLogger(__name__)

EXCHANGE_COMANDOS = "campoconecta.comandos"
EXCHANGE_EVENTOS = "campoconecta.eventos"

BACKOFF_SEGUNDOS = (1, 2, 4, 8, 16)
MAX_TENTATIVAS = len(BACKOFF_SEGUNDOS)
LOTE_PADRAO = 100
INTERVALO_PADRAO_S = 0.5


def _uuid_str(valor: uuid.UUID | str) -> str:
    return str(uuid.UUID(str(valor)))


def registrar(
    conn: psycopg.Connection,
    *,
    exchange: str,
    routing_key: str,
    tipo: str,
    aggregate_id: uuid.UUID | str,
    aggregate_version: int,
    correlation_id: uuid.UUID | str,
    causation_id: uuid.UUID | str,
    payload: dict[str, Any],
    saga_id: uuid.UUID | str | None = None,
    operation_id: uuid.UUID | str | None = None,
    schema_version: int = 1,
    message_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Grava uma mensagem no outbox dentro da transação local aberta em `conn`."""
    mid = message_id or uuid.uuid4()
    conn.execute(
        "INSERT INTO outbox ("
        " message_id, exchange, routing_key, type, schema_version,"
        " aggregate_id, aggregate_version, correlation_id, causation_id,"
        " saga_id, operation_id, payload"
        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            mid,
            exchange,
            routing_key,
            tipo,
            schema_version,
            _uuid_str(aggregate_id),
            aggregate_version,
            _uuid_str(correlation_id),
            _uuid_str(causation_id),
            _uuid_str(saga_id) if saga_id is not None else None,
            _uuid_str(operation_id) if operation_id is not None else None,
            Jsonb(payload),
        ),
    )
    return mid


def registrar_comando(
    conn: psycopg.Connection,
    *,
    servico_destino: str,
    tipo: str,
    aggregate_id: uuid.UUID | str,
    aggregate_version: int,
    correlation_id: uuid.UUID | str,
    causation_id: uuid.UUID | str,
    payload: dict[str, Any],
    saga_id: uuid.UUID | str,
    operation_id: uuid.UUID | str,
    schema_version: int = 1,
    message_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Atalho para comandos da SAGA (`campoconecta.comandos`, chave `<destino>.<Comando>`)."""
    return registrar(
        conn,
        exchange=EXCHANGE_COMANDOS,
        routing_key=f"{servico_destino}.{tipo}",
        tipo=tipo,
        aggregate_id=aggregate_id,
        aggregate_version=aggregate_version,
        correlation_id=correlation_id,
        causation_id=causation_id,
        payload=payload,
        saga_id=saga_id,
        operation_id=operation_id,
        schema_version=schema_version,
        message_id=message_id,
    )


def registrar_evento(
    conn: psycopg.Connection,
    *,
    servico_emissor: str,
    tipo: str,
    aggregate_id: uuid.UUID | str,
    aggregate_version: int,
    correlation_id: uuid.UUID | str,
    causation_id: uuid.UUID | str,
    payload: dict[str, Any],
    saga_id: uuid.UUID | str | None = None,
    operation_id: uuid.UUID | str | None = None,
    schema_version: int = 1,
    message_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Atalho para respostas e eventos (`campoconecta.eventos`, chave `<emissor>.<Tipo>`)."""
    return registrar(
        conn,
        exchange=EXCHANGE_EVENTOS,
        routing_key=f"{servico_emissor}.{tipo}",
        tipo=tipo,
        aggregate_id=aggregate_id,
        aggregate_version=aggregate_version,
        correlation_id=correlation_id,
        causation_id=causation_id,
        payload=payload,
        saga_id=saga_id,
        operation_id=operation_id,
        schema_version=schema_version,
        message_id=message_id,
    )


def montar_envelope(linha: dict[str, Any]) -> dict[str, Any]:
    """Serializa uma linha da tabela `outbox` no envelope canônico (06-mensagens.md §2)."""
    ocorrido = linha["occurred_at"]
    occurred_iso = ocorrido.isoformat() if isinstance(ocorrido, datetime) else str(ocorrido)
    envelope: dict[str, Any] = {
        "messageId": str(linha["message_id"]),
        "type": linha["type"],
        "schemaVersion": int(linha["schema_version"]),
        "occurredAt": occurred_iso,
        "correlationId": str(linha["correlation_id"]),
        "causationId": str(linha["causation_id"]),
        "aggregateId": str(linha["aggregate_id"]),
        "aggregateVersion": int(linha["aggregate_version"]),
        "payload": linha["payload"],
    }
    if linha.get("saga_id") is not None:
        envelope["sagaId"] = str(linha["saga_id"])
    if linha.get("operation_id") is not None:
        envelope["operationId"] = str(linha["operation_id"])
    return envelope


def calcular_backoff_s(tentativa: int, jitter: float | None = None) -> float:
    """Calcula atraso exponencial (1s, 2s, 4s, 8s, 16s) com jitter de ±20%."""
    indice = min(max(tentativa - 1, 0), len(BACKOFF_SEGUNDOS) - 1)
    fator = jitter if jitter is not None else random.uniform(0.8, 1.2)
    return BACKOFF_SEGUNDOS[indice] * fator


def declarar_exchanges(canal: Any) -> None:
    canal.exchange_declare(exchange=EXCHANGE_COMANDOS, exchange_type="direct", durable=True)
    canal.exchange_declare(exchange=EXCHANGE_EVENTOS, exchange_type="topic", durable=True)


def metricas(conn: psycopg.Connection) -> dict[str, Any]:
    """Métricas mínimas do outbox (02-dados-outbox.md §9.4)."""
    linha = conn.execute(
        "SELECT"
        " count(*) FILTER (WHERE status = 'PENDENTE') AS pendentes,"
        " count(*) FILTER (WHERE status = 'PUBLICADA') AS publicadas,"
        " count(*) FILTER (WHERE status = 'FALHA') AS falhas,"
        " COALESCE(EXTRACT(EPOCH FROM (now() - min(occurred_at)"
        "   FILTER (WHERE status = 'PENDENTE'))), 0) AS lag_segundos"
        " FROM outbox"
    ).fetchone()
    return {
        "outbox_pendentes": int(linha["pendentes"]),
        "outbox_publicadas_total": int(linha["publicadas"]),
        "outbox_falhas_total": int(linha["falhas"]),
        "outbox_lag_segundos": round(float(linha["lag_segundos"]), 3),
    }


class RelayOutbox:
    """Worker de publicação do outbox no RabbitMQ em thread dedicada."""

    def __init__(
        self,
        rabbitmq_url: str,
        *,
        intervalo_s: float = INTERVALO_PADRAO_S,
        tamanho_lote: int = LOTE_PADRAO,
        max_tentativas: int = MAX_TENTATIVAS,
    ):
        self.rabbitmq_url = rabbitmq_url
        self.intervalo_s = intervalo_s
        self.tamanho_lote = tamanho_lote
        self.max_tentativas = max_tentativas
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None
        self._conexao: pika.BlockingConnection | None = None
        self._canal: Any = None

    def iniciar(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._parar.clear()
        self._thread = threading.Thread(target=self._executar, name="outbox-relay", daemon=True)
        self._thread.start()
        log.info("Relay do outbox iniciado (intervalo=%.2fs, lote=%d).",
                 self.intervalo_s, self.tamanho_lote)

    def parar(self, timeout: float = 5.0) -> None:
        self._parar.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        log.info("Relay do outbox encerrado.")

    def _conectar(self) -> Any:
        if self._conexao is not None and self._conexao.is_open and self._canal is not None and self._canal.is_open:
            return self._canal
        self._fechar_conexao()
        params = pika.URLParameters(self.rabbitmq_url)
        params.heartbeat = 30
        params.blocked_connection_timeout = 15
        self._conexao = pika.BlockingConnection(params)
        self._canal = self._conexao.channel()
        declarar_exchanges(self._canal)
        self._canal.confirm_delivery()
        return self._canal

    def _fechar_conexao(self) -> None:
        try:
            if self._conexao is not None and self._conexao.is_open:
                self._conexao.close()
        except Exception:
            pass
        finally:
            self._conexao = None
            self._canal = None

    def _publicar_linha(self, canal: Any, linha: dict[str, Any]) -> None:
        envelope = montar_envelope(linha)
        corpo = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        props = pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
            message_id=envelope["messageId"],
            correlation_id=envelope["correlationId"],
            type=envelope["type"],
        )
        canal.basic_publish(
            exchange=linha["exchange"],
            routing_key=linha["routing_key"],
            body=corpo,
            properties=props,
            mandatory=False,
        )

    def processar_lote(self, canal: Any | None = None) -> int:
        """Processa um lote pendente do outbox. Retorna quantas linhas foram publicadas."""
        publicadas = 0
        with db.conexao() as conn:
            linhas = conn.execute(
                "SELECT * FROM outbox"
                " WHERE status = 'PENDENTE' AND next_attempt_at <= now()"
                " ORDER BY id"
                " LIMIT %s"
                " FOR UPDATE SKIP LOCKED",
                (self.tamanho_lote,),
            ).fetchall()

            if not linhas:
                return 0

            canal_ativo = canal
            for linha in linhas:
                cid = str(linha["correlation_id"])
                mid = str(linha["message_id"])
                try:
                    if canal_ativo is None:
                        canal_ativo = self._conectar()
                    self._publicar_linha(canal_ativo, linha)
                    conn.execute(
                        "UPDATE outbox SET status = 'PUBLICADA', published_at = now(), ultimo_erro = NULL"
                        " WHERE id = %s",
                        (linha["id"],),
                    )
                    publicadas += 1
                    log.info(
                        "Outbox publicada: type=%s messageId=%s correlationId=%s routingKey=%s",
                        linha["type"], mid, cid, linha["routing_key"],
                    )
                except Exception as exc:
                    if canal is None:
                        self._fechar_conexao()
                        canal_ativo = None
                    tentativas = int(linha["attempts"]) + 1
                    erro_txt = f"{type(exc).__name__}: {exc}"[:500]
                    if tentativas >= self.max_tentativas:
                        conn.execute(
                            "UPDATE outbox SET status = 'FALHA', attempts = %s, ultimo_erro = %s"
                            " WHERE id = %s",
                            (tentativas, erro_txt, linha["id"]),
                        )
                        log.error(
                            "ALERTA outbox em FALHA após %d tentativas: type=%s messageId=%s"
                            " correlationId=%s erro=%s",
                            tentativas, linha["type"], mid, cid, erro_txt,
                        )
                    else:
                        atraso = calcular_backoff_s(tentativas)
                        proxima = datetime.now(timezone.utc) + timedelta(seconds=atraso)
                        conn.execute(
                            "UPDATE outbox SET attempts = %s, next_attempt_at = %s, ultimo_erro = %s"
                            " WHERE id = %s",
                            (tentativas, proxima, erro_txt, linha["id"]),
                        )
                        log.warning(
                            "Falha ao publicar outbox (tentativa %d/%d, próxima em %.2fs):"
                            " type=%s messageId=%s correlationId=%s erro=%s",
                            tentativas, self.max_tentativas, atraso,
                            linha["type"], mid, cid, erro_txt,
                        )
        return publicadas

    def _executar(self) -> None:
        try:
            while not self._parar.is_set():
                try:
                    if self._conexao is not None and self._conexao.is_open:
                        self._conexao.process_data_events(time_limit=0)
                    enviadas = self.processar_lote()
                    if enviadas >= self.tamanho_lote:
                        continue
                except Exception as exc:
                    log.warning("Erro no ciclo do relay do outbox: %s", exc)
                    self._fechar_conexao()
                self._parar.wait(self.intervalo_s)
        finally:
            self._fechar_conexao()
