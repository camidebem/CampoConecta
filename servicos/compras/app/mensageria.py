"""Inbox idempotente e consumidor RabbitMQ reutilizável (docs/parte2/02-dados-outbox.md §8–§9).

Uso:
    consumidor = Consumidor(
        rabbitmq_url=config.rabbitmq_url,
        fila="compras.projecao",
        bindings=[(EXCHANGE_EVENTOS, "compras.*")],
    )
    consumidor.registrar("CompraCriada", handler_fn)
    consumidor.iniciar()

Garantias:
- `INSERT INTO inbox` e o `handler(conn, envelope)` rodam na **mesma transação local**.
- Mensagem repetida (mesmo `messageId` na mesma `fila`) é ignorada e confirmada com `ack`.
- `ErroPermanente` (payload inválido, `type` desconhecido, `schemaVersion` não suportada)
  vai direto para a DLQ `<fila>.dlq`, sem consumir tentativas de retry.
- Erros transitórios (`ErroTransitorio`, falhas de banco/rede/timeout) vão para filas de
  retry com TTL (`1s, 2s, 4s, 8s, 16s` com jitter ±20%), sem bloquear a fila principal;
  após 5 tentativas a mensagem vai para `<fila>.dlq`.
- O `ack` na mensagem original só ocorre após o `COMMIT` (ou após publicação confirmada
  em retry/DLQ).
"""

import json
import logging
import random
import threading
import uuid
from dataclasses import dataclass
from typing import Any, Callable

import pika
import psycopg
from psycopg import errors as pg_errors
from psycopg_pool import PoolTimeout

from . import db
from .outbox import BACKOFF_SEGUNDOS, MAX_TENTATIVAS, declarar_exchanges

log = logging.getLogger(__name__)

EXCHANGE_RETRY = "campoconecta.retry"
EXCHANGE_DLQ = "campoconecta.dlq"

_CAMPOS_UUID_OBRIGATORIOS = ("messageId", "correlationId", "causationId", "aggregateId")


class ErroPermanente(Exception):
    """Falha não recuperável: envia a mensagem direto para a DLQ sem retry."""


class ErroTransitorio(Exception):
    """Falha temporária: envia a mensagem para a fila de retry com TTL."""


@dataclass(frozen=True)
class _RegistroHandler:
    funcao: Callable[[psycopg.Connection, dict[str, Any]], None]
    versoes: frozenset[int]


def validar_envelope(corpo: bytes) -> dict[str, Any]:
    """Decodifica e valida o envelope canônico (06-mensagens.md §2)."""
    try:
        envelope = json.loads(corpo.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ErroPermanente(f"JSON inválido no corpo da mensagem: {exc}") from exc

    if not isinstance(envelope, dict):
        raise ErroPermanente("Envelope da mensagem deve ser um objeto JSON.")

    tipo = envelope.get("type")
    if not isinstance(tipo, str) or not tipo.strip():
        raise ErroPermanente("Campo 'type' ausente ou inválido.")

    versao = envelope.get("schemaVersion")
    if not isinstance(versao, int) or isinstance(versao, bool) or versao < 1:
        raise ErroPermanente("Campo 'schemaVersion' ausente ou inválido.")

    agg_ver = envelope.get("aggregateVersion")
    if not isinstance(agg_ver, int) or isinstance(agg_ver, bool) or agg_ver < 0:
        raise ErroPermanente("Campo 'aggregateVersion' ausente ou inválido.")

    if not isinstance(envelope.get("occurredAt"), str) or not envelope["occurredAt"].strip():
        raise ErroPermanente("Campo 'occurredAt' ausente ou inválido.")

    if not isinstance(envelope.get("payload"), dict):
        raise ErroPermanente("Campo 'payload' deve ser um objeto JSON.")

    for campo in _CAMPOS_UUID_OBRIGATORIOS:
        valor = envelope.get(campo)
        if not isinstance(valor, str):
            raise ErroPermanente(f"Campo '{campo}' ausente ou inválido.")
        try:
            uuid.UUID(valor)
        except ValueError as exc:
            raise ErroPermanente(f"Campo '{campo}' não é um UUID válido.") from exc

    for opcional in ("sagaId", "operationId"):
        valor = envelope.get(opcional)
        if valor is not None:
            if not isinstance(valor, str):
                raise ErroPermanente(f"Campo '{opcional}' inválido.")
            try:
                uuid.UUID(valor)
            except ValueError as exc:
                raise ErroPermanente(f"Campo '{opcional}' não é um UUID válido.") from exc

    return envelope


def declarar_topologia_fila(
    canal: Any,
    fila: str,
    bindings: list[tuple[str, str]],
) -> None:
    """Declara exchanges, fila principal, filas de retry com TTL e DLQ."""
    declarar_exchanges(canal)
    canal.exchange_declare(exchange=EXCHANGE_RETRY, exchange_type="direct", durable=True)
    canal.exchange_declare(exchange=EXCHANGE_DLQ, exchange_type="direct", durable=True)

    canal.queue_declare(queue=fila, durable=True)
    for exchange, routing_key in bindings:
        canal.queue_bind(queue=fila, exchange=exchange, routing_key=routing_key)
    # Retorno das filas de retry após expiração do TTL.
    canal.queue_bind(queue=fila, exchange=EXCHANGE_RETRY, routing_key=fila)

    dlq = f"{fila}.dlq"
    canal.queue_declare(queue=dlq, durable=True)
    canal.queue_bind(queue=dlq, exchange=EXCHANGE_DLQ, routing_key=dlq)

    for indice, segundos in enumerate(BACKOFF_SEGUNDOS, start=1):
        fila_retry = f"{fila}.retry.{indice}"
        canal.queue_declare(
            queue=fila_retry,
            durable=True,
            arguments={
                "x-message-ttl": int(segundos * 1000),
                "x-dead-letter-exchange": EXCHANGE_RETRY,
                "x-dead-letter-routing-key": fila,
            },
        )


def _eh_erro_transitorio_banco(exc: Exception) -> bool:
    return isinstance(
        exc,
        (
            ErroTransitorio,
            PoolTimeout,
            psycopg.OperationalError,
            pg_errors.DeadlockDetected,
            pg_errors.SerializationFailure,
            TimeoutError,
        ),
    )


class Consumidor:
    """Consumidor RabbitMQ reutilizável com inbox transacional, retry por TTL e DLQ."""

    def __init__(
        self,
        *,
        rabbitmq_url: str,
        fila: str,
        bindings: list[tuple[str, str]],
        prefetch: int = 1,
        max_tentativas: int = MAX_TENTATIVAS,
        reconexao_s: float = 2.0,
    ):
        self.rabbitmq_url = rabbitmq_url
        self.fila = fila
        self.bindings = list(bindings)
        self.prefetch = prefetch
        self.max_tentativas = max_tentativas
        self.reconexao_s = reconexao_s
        self._handlers: dict[str, _RegistroHandler] = {}
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def dlq(self) -> str:
        return f"{self.fila}.dlq"

    def registrar(
        self,
        tipo: str,
        handler: Callable[[psycopg.Connection, dict[str, Any]], None],
        *,
        versoes: set[int] | tuple[int, ...] = (1,),
    ) -> None:
        """Registra um handler para um tipo de mensagem e versões de schema suportadas."""
        if not tipo or not tipo.strip():
            raise ValueError("Tipo de mensagem deve ser não vazio.")
        if not versoes:
            raise ValueError("Informe ao menos uma versão de schema suportada.")
        self._handlers[tipo] = _RegistroHandler(funcao=handler, versoes=frozenset(versoes))

    def processar_mensagem(self, corpo: bytes) -> str:
        """Valida o envelope, deduplica na `inbox` e aplica o handler na mesma transação.

        Retorna `'PROCESSADA'` ou `'DUPLICADA'`.
        Levanta `ErroPermanente` para payload/tipo/versão inválidos, ou propaga
        erros transitórios/de execução após rollback automático.
        """
        envelope = validar_envelope(corpo)
        tipo = envelope["type"]
        versao = envelope["schemaVersion"]
        registro = self._handlers.get(tipo)
        if registro is None:
            raise ErroPermanente(f"Tipo de mensagem não registrado em {self.fila}: {tipo}")
        if versao not in registro.versoes:
            raise ErroPermanente(
                f"schemaVersion={versao} não suportada para {tipo} em {self.fila}"
            )

        message_id = uuid.UUID(envelope["messageId"])
        cid = envelope["correlationId"]

        with db.conexao() as conn:
            inserida = conn.execute(
                "INSERT INTO inbox (fila, message_id, type) VALUES (%s, %s, %s)"
                " ON CONFLICT (fila, message_id) DO NOTHING RETURNING message_id",
                (self.fila, message_id, tipo),
            ).fetchone()
            if inserida is None:
                log.info(
                    "Mensagem duplicada ignorada pela inbox: fila=%s type=%s messageId=%s correlationId=%s",
                    self.fila, tipo, message_id, cid,
                )
                return "DUPLICADA"

            registro.funcao(conn, envelope)

        log.info(
            "Mensagem processada: fila=%s type=%s messageId=%s correlationId=%s",
            self.fila, tipo, message_id, cid,
        )
        return "PROCESSADA"

    def iniciar(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._parar.clear()
        self._thread = threading.Thread(
            target=self._executar, name=f"consumidor-{self.fila}", daemon=True
        )
        self._thread.start()
        log.info("Consumidor iniciado: fila=%s tipos=%s", self.fila, sorted(self._handlers))

    def parar(self, timeout: float = 5.0) -> None:
        self._parar.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        log.info("Consumidor encerrado: fila=%s", self.fila)

    def _publicar_retry(
        self,
        canal: Any,
        corpo: bytes,
        props_originais: Any,
        tentativa: int,
        erro: str,
    ) -> None:
        indice = min(tentativa, len(BACKOFF_SEGUNDOS))
        atraso_ms = int(BACKOFF_SEGUNDOS[indice - 1] * 1000 * random.uniform(0.8, 1.2))
        headers = dict((props_originais.headers or {}) if props_originais else {})
        headers.update({
            "x-tentativas": tentativa,
            "x-ultimo-erro": erro[:500],
            "x-fila-origem": self.fila,
        })
        props = pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
            expiration=str(max(atraso_ms, 100)),
            message_id=getattr(props_originais, "message_id", None),
            correlation_id=getattr(props_originais, "correlation_id", None),
            type=getattr(props_originais, "type", None),
            headers=headers,
        )
        canal.basic_publish(
            exchange="",
            routing_key=f"{self.fila}.retry.{indice}",
            body=corpo,
            properties=props,
            mandatory=False,
        )

    def _publicar_dlq(
        self,
        canal: Any,
        corpo: bytes,
        props_originais: Any,
        tentativas: int,
        tipo_erro: str,
        erro: str,
    ) -> None:
        headers = dict((props_originais.headers or {}) if props_originais else {})
        headers.update({
            "x-tentativas": tentativas,
            "x-tipo-erro": tipo_erro,
            "x-erro": erro[:500],
            "x-fila-origem": self.fila,
        })
        props = pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
            message_id=getattr(props_originais, "message_id", None),
            correlation_id=getattr(props_originais, "correlation_id", None),
            type=getattr(props_originais, "type", None),
            headers=headers,
        )
        canal.basic_publish(
            exchange=EXCHANGE_DLQ,
            routing_key=self.dlq,
            body=corpo,
            properties=props,
            mandatory=False,
        )

    def tratar_entrega(self, canal: Any, method: Any, properties: Any, corpo: bytes) -> str:
        """Trata uma entrega do RabbitMQ: processa, reencaminha para retry ou envia à DLQ."""
        headers = (properties.headers or {}) if properties else {}
        tentativas = int(headers.get("x-tentativas", 0))
        cid = getattr(properties, "correlation_id", None) or "-"
        mid = getattr(properties, "message_id", None) or "-"

        try:
            resultado = self.processar_mensagem(corpo)
            canal.basic_ack(delivery_tag=method.delivery_tag)
            return resultado
        except ErroPermanente as exc:
            log.error(
                "Erro permanente; enviando direto à DLQ: fila=%s dlq=%s messageId=%s"
                " correlationId=%s erro=%s",
                self.fila, self.dlq, mid, cid, exc,
            )
            self._publicar_dlq(canal, corpo, properties, tentativas, "PERMANENTE", str(exc))
            canal.basic_ack(delivery_tag=method.delivery_tag)
            return "DLQ"
        except Exception as exc:
            erro_txt = f"{type(exc).__name__}: {exc}"
            classificacao = "TRANSITORIO" if _eh_erro_transitorio_banco(exc) else "EXECUCAO"
            if tentativas < self.max_tentativas:
                proxima = tentativas + 1
                log.warning(
                    "Falha (%s) no consumo; enviando para retry %d/%d: fila=%s messageId=%s"
                    " correlationId=%s erro=%s",
                    classificacao, proxima, self.max_tentativas, self.fila, mid, cid, erro_txt,
                )
                self._publicar_retry(canal, corpo, properties, proxima, erro_txt)
                canal.basic_ack(delivery_tag=method.delivery_tag)
                return "RETRY"

            log.error(
                "Tentativas esgotadas (%d); enviando à DLQ: fila=%s dlq=%s messageId=%s"
                " correlationId=%s erro=%s",
                tentativas, self.fila, self.dlq, mid, cid, erro_txt,
            )
            self._publicar_dlq(canal, corpo, properties, tentativas, "TENTATIVAS_ESGOTADAS", erro_txt)
            canal.basic_ack(delivery_tag=method.delivery_tag)
            return "DLQ"

    def _executar(self) -> None:
        while not self._parar.is_set():
            conexao = None
            try:
                params = pika.URLParameters(self.rabbitmq_url)
                params.heartbeat = 30
                params.blocked_connection_timeout = 15
                conexao = pika.BlockingConnection(params)
                canal = conexao.channel()
                declarar_topologia_fila(canal, self.fila, self.bindings)
                canal.confirm_delivery()
                canal.basic_qos(prefetch_count=self.prefetch)

                for method, properties, corpo in canal.consume(
                    queue=self.fila, auto_ack=False, inactivity_timeout=1.0
                ):
                    if self._parar.is_set():
                        break
                    if method is None:
                        continue
                    self.tratar_entrega(canal, method, properties, corpo)
            except Exception as exc:
                if not self._parar.is_set():
                    log.warning("Conexão do consumidor %s interrompida: %s. Reconectando em %.1fs.",
                                self.fila, exc, self.reconexao_s)
                    self._parar.wait(self.reconexao_s)
            finally:
                try:
                    if conexao is not None and conexao.is_open:
                        conexao.close()
                except Exception:
                    pass
