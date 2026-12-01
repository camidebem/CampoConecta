"""Testes unitários de outbox, relay, inbox e consumidor reutilizável (J-01 e J-02).

Executa localmente sem exigir Docker, PostgreSQL ou RabbitMQ:
    python3 scripts/testar-mensageria.py
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import importlib
import json
from pathlib import Path
import sys
import types
import unittest
import uuid


RAIZ = Path(__file__).resolve().parent.parent


def _instalar_stubs_se_ausentes() -> None:
    """Permite importar outbox/mensageria fora do contêiner sem instalar pika/psycopg no host."""
    if "pika" not in sys.modules:
        pika_mod = types.ModuleType("pika")

        class BasicProperties:
            def __init__(self, **kwargs):
                self.headers = kwargs.get("headers")
                self.message_id = kwargs.get("message_id")
                self.correlation_id = kwargs.get("correlation_id")
                self.type = kwargs.get("type")
                self.delivery_mode = kwargs.get("delivery_mode")
                self.content_type = kwargs.get("content_type")
                self.expiration = kwargs.get("expiration")

        pika_mod.BasicProperties = BasicProperties
        pika_mod.URLParameters = lambda url: types.SimpleNamespace(url=url)
        pika_mod.BlockingConnection = object
        sys.modules["pika"] = pika_mod

    if "psycopg" not in sys.modules:
        psycopg_mod = types.ModuleType("psycopg")

        class OperationalError(Exception):
            pass

        class DeadlockDetected(Exception):
            pass

        class SerializationFailure(Exception):
            pass

        psycopg_mod.Connection = object
        psycopg_mod.OperationalError = OperationalError

        errors_mod = types.ModuleType("psycopg.errors")
        errors_mod.DeadlockDetected = DeadlockDetected
        errors_mod.SerializationFailure = SerializationFailure
        psycopg_mod.errors = errors_mod

        rows_mod = types.ModuleType("psycopg.rows")
        rows_mod.dict_row = object()
        psycopg_mod.rows = rows_mod

        types_mod = types.ModuleType("psycopg.types")
        json_mod = types.ModuleType("psycopg.types.json")
        json_mod.Jsonb = lambda obj: obj
        types_mod.json = json_mod
        psycopg_mod.types = types_mod

        sys.modules["psycopg"] = psycopg_mod
        sys.modules["psycopg.errors"] = errors_mod
        sys.modules["psycopg.rows"] = rows_mod
        sys.modules["psycopg.types"] = types_mod
        sys.modules["psycopg.types.json"] = json_mod

    if "psycopg_pool" not in sys.modules:
        pool_mod = types.ModuleType("psycopg_pool")

        class PoolTimeout(Exception):
            pass

        pool_mod.PoolTimeout = PoolTimeout
        pool_mod.ConnectionPool = object
        sys.modules["psycopg_pool"] = pool_mod


_instalar_stubs_se_ausentes()
sys.path.insert(0, str(RAIZ / "servicos" / "compras"))
outbox = importlib.import_module("app.outbox")
mensageria = importlib.import_module("app.mensageria")
db = importlib.import_module("app.db")


class _CursorFalso:
    def __init__(self, rows):
        self._rows = list(rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _BancoMemoria:
    def __init__(self):
        self.outbox: list[dict] = []
        self.inbox: set[tuple[str, str]] = set()
        self.efeitos: list[dict] = []

    @contextmanager
    def conexao(self, timeout=None):
        snapshot_outbox = [dict(r) for r in self.outbox]
        snapshot_inbox = set(self.inbox)
        snapshot_efeitos = list(self.efeitos)
        conn = _ConexaoMemoria(self)
        try:
            yield conn
        except Exception:
            self.outbox = snapshot_outbox
            self.inbox = snapshot_inbox
            self.efeitos = snapshot_efeitos
            raise


class _ConexaoMemoria:
    def __init__(self, banco: _BancoMemoria):
        self.banco = banco

    def execute(self, sql: str, params=()):
        s = " ".join(sql.split())
        if s.startswith("INSERT INTO outbox"):
            mid, ex, rk, tipo, sv, aid, av, cid, caus, sid, oid, payload = params
            self.banco.outbox.append({
                "id": len(self.banco.outbox) + 1,
                "message_id": mid,
                "exchange": ex,
                "routing_key": rk,
                "type": tipo,
                "schema_version": sv,
                "aggregate_id": aid,
                "aggregate_version": av,
                "correlation_id": cid,
                "causation_id": caus,
                "saga_id": sid,
                "operation_id": oid,
                "payload": payload,
                "occurred_at": datetime.now(timezone.utc),
                "published_at": None,
                "attempts": 0,
                "next_attempt_at": datetime.now(timezone.utc),
                "ultimo_erro": None,
                "status": "PENDENTE",
            })
            return _CursorFalso([])

        if s.startswith("SELECT * FROM outbox WHERE status = 'PENDENTE'"):
            agora = datetime.now(timezone.utc)
            pendentes = [
                r for r in self.banco.outbox
                if r["status"] == "PENDENTE" and r["next_attempt_at"] <= agora
            ]
            return _CursorFalso(pendentes[: params[0]])

        if s.startswith("UPDATE outbox SET status = 'PUBLICADA'"):
            for r in self.banco.outbox:
                if r["id"] == params[0]:
                    r["status"] = "PUBLICADA"
                    r["published_at"] = datetime.now(timezone.utc)
                    r["ultimo_erro"] = None
            return _CursorFalso([])

        if s.startswith("UPDATE outbox SET status = 'FALHA'"):
            tentativas, erro, linha_id = params
            for r in self.banco.outbox:
                if r["id"] == linha_id:
                    r["status"] = "FALHA"
                    r["attempts"] = tentativas
                    r["ultimo_erro"] = erro
            return _CursorFalso([])

        if s.startswith("UPDATE outbox SET attempts = %s, next_attempt_at"):
            tentativas, proxima, erro, linha_id = params
            for r in self.banco.outbox:
                if r["id"] == linha_id:
                    r["attempts"] = tentativas
                    r["next_attempt_at"] = proxima
                    r["ultimo_erro"] = erro
            return _CursorFalso([])

        if s.startswith("INSERT INTO inbox"):
            fila, mid, _tipo = params
            chave = (fila, str(mid))
            if chave in self.banco.inbox:
                return _CursorFalso([])
            self.banco.inbox.add(chave)
            return _CursorFalso([{"message_id": mid}])

        raise AssertionError(f"SQL não simulado: {s}")


class _CanalFalso:
    def __init__(self, falhar_em_publish: bool = False):
        self.falhar_em_publish = falhar_em_publish
        self.publicacoes: list[dict] = []
        self.acks: list[int] = []
        self.exchanges: list[tuple[str, str]] = []
        self.filas: list[tuple[str, dict | None]] = []
        self.bindings: list[tuple[str, str, str]] = []

    def exchange_declare(self, exchange, exchange_type, durable=True):
        self.exchanges.append((exchange, exchange_type))

    def queue_declare(self, queue, durable=True, arguments=None):
        self.filas.append((queue, arguments))

    def queue_bind(self, queue, exchange, routing_key):
        self.bindings.append((queue, exchange, routing_key))

    def basic_publish(self, exchange, routing_key, body, properties=None, mandatory=False):
        if self.falhar_em_publish:
            raise RuntimeError("broker indisponível")
        self.publicacoes.append({
            "exchange": exchange,
            "routing_key": routing_key,
            "body": body,
            "properties": properties,
        })

    def basic_ack(self, delivery_tag):
        self.acks.append(delivery_tag)


def _envelope_exemplo(**overrides) -> dict:
    base = {
        "messageId": str(uuid.uuid4()),
        "type": "CompraCriada",
        "schemaVersion": 1,
        "occurredAt": datetime.now(timezone.utc).isoformat(),
        "correlationId": str(uuid.uuid4()),
        "causationId": str(uuid.uuid4()),
        "aggregateId": str(uuid.uuid4()),
        "aggregateVersion": 1,
        "payload": {"compraId": str(uuid.uuid4())},
    }
    base.update(overrides)
    return base


class TesteOutboxEMensageria(unittest.TestCase):
    def setUp(self):
        self.banco = _BancoMemoria()
        self._conexao_original = db.conexao
        db.conexao = self.banco.conexao

    def tearDown(self):
        db.conexao = self._conexao_original

    def test_outbox_publicacao_e_envelope_canonico(self):
        compra_id = uuid.uuid4()
        saga_id = uuid.uuid4()
        op_id = uuid.uuid4()
        cid = uuid.uuid4()

        with db.conexao() as conn:
            mid = outbox.registrar_comando(
                conn,
                servico_destino="editais",
                tipo="AlocarDemanda",
                aggregate_id=compra_id,
                aggregate_version=1,
                correlation_id=cid,
                causation_id=cid,
                saga_id=saga_id,
                operation_id=op_id,
                payload={"compraId": str(compra_id)},
            )

        relay = outbox.RelayOutbox("amqp://guest:guest@localhost:5672/cc")
        canal = _CanalFalso()
        self.assertEqual(relay.processar_lote(canal=canal), 1)
        self.assertEqual(len(canal.publicacoes), 1)
        pub = canal.publicacoes[0]
        self.assertEqual(pub["exchange"], outbox.EXCHANGE_COMANDOS)
        self.assertEqual(pub["routing_key"], "editais.AlocarDemanda")
        self.assertEqual(pub["properties"].delivery_mode, 2)

        env = json.loads(pub["body"].decode("utf-8"))
        self.assertEqual(env["messageId"], str(mid))
        self.assertEqual(env["sagaId"], str(saga_id))
        self.assertEqual(env["operationId"], str(op_id))
        self.assertEqual(self.banco.outbox[0]["status"], "PUBLICADA")

    def test_outbox_backoff_e_falha_apos_limite(self):
        cid = uuid.uuid4()
        with db.conexao() as conn:
            outbox.registrar_evento(
                conn,
                servico_emissor="compras",
                tipo="CompraCriada",
                aggregate_id=uuid.uuid4(),
                aggregate_version=1,
                correlation_id=cid,
                causation_id=cid,
                payload={"compraId": str(uuid.uuid4())},
            )

        relay = outbox.RelayOutbox("amqp://guest:guest@localhost:5672/cc", max_tentativas=2)
        canal_falho = _CanalFalso(falhar_em_publish=True)

        self.assertEqual(relay.processar_lote(canal=canal_falho), 0)
        self.assertEqual(self.banco.outbox[0]["status"], "PENDENTE")
        self.assertEqual(self.banco.outbox[0]["attempts"], 1)

        # Simula expiração do backoff para a última tentativa.
        self.banco.outbox[0]["next_attempt_at"] = datetime.now(timezone.utc)
        self.assertEqual(relay.processar_lote(canal=canal_falho), 0)
        self.assertEqual(self.banco.outbox[0]["status"], "FALHA")
        self.assertEqual(self.banco.outbox[0]["attempts"], 2)

    def test_inbox_deduplicacao_e_rollback_atomico(self):
        consumidor = mensageria.Consumidor(
            rabbitmq_url="amqp://guest:guest@localhost:5672/cc",
            fila="compras.projecao",
            bindings=[(outbox.EXCHANGE_EVENTOS, "compras.*")],
        )
        chamadas = []

        def handler(conn, env):
            if env["payload"].get("falhar"):
                raise mensageria.ErroTransitorio("compra ainda pendente")
            chamadas.append(env["messageId"])
            conn.banco.efeitos.append(env["payload"])

        consumidor.registrar("CompraCriada", handler)

        # 1) Falha transitória faz rollback completo da inbox.
        env_falha = _envelope_exemplo(payload={"falhar": True})
        with self.assertRaises(mensageria.ErroTransitorio):
            consumidor.processar_mensagem(json.dumps(env_falha).encode())
        self.assertEqual(len(self.banco.inbox), 0)
        self.assertEqual(len(self.banco.efeitos), 0)

        # 2) Sucesso grava inbox + efeito; reentrega ignora handler.
        env_ok = _envelope_exemplo(payload={"compraId": "ok"})
        corpo = json.dumps(env_ok).encode()
        self.assertEqual(consumidor.processar_mensagem(corpo), "PROCESSADA")
        self.assertEqual(consumidor.processar_mensagem(corpo), "DUPLICADA")
        self.assertEqual(len(chamadas), 1)
        self.assertEqual(len(self.banco.efeitos), 1)

    def test_consumidor_retry_ttl_e_dlq(self):
        consumidor = mensageria.Consumidor(
            rabbitmq_url="amqp://guest:guest@localhost:5672/cc",
            fila="compras.recebimentos",
            bindings=[(outbox.EXCHANGE_EVENTOS, "entregas.EntregaRecebida")],
            max_tentativas=5,
        )
        consumidor.registrar(
            "EntregaRecebida",
            lambda _conn, _env: (_ for _ in ()).throw(mensageria.ErroTransitorio("aguardando SAGA")),
        )

        canal = _CanalFalso()
        method = types.SimpleNamespace(delivery_tag=10)

        # Erro permanente (JSON inválido) vai direto para a DLQ.
        res = consumidor.tratar_entrega(canal, method, None, b"{json-quebrado")
        self.assertEqual(res, "DLQ")
        self.assertEqual(canal.publicacoes[-1]["exchange"], mensageria.EXCHANGE_DLQ)
        self.assertEqual(canal.publicacoes[-1]["routing_key"], "compras.recebimentos.dlq")
        self.assertEqual(canal.publicacoes[-1]["properties"].headers["x-tipo-erro"], "PERMANENTE")
        self.assertIn(10, canal.acks)

        # Erro transitório (tentativa 0 -> retry 1).
        corpo = json.dumps(_envelope_exemplo(type="EntregaRecebida")).encode()
        props = types.SimpleNamespace(headers={}, message_id="m1", correlation_id="c1", type="EntregaRecebida")
        res = consumidor.tratar_entrega(canal, types.SimpleNamespace(delivery_tag=11), props, corpo)
        self.assertEqual(res, "RETRY")
        self.assertEqual(canal.publicacoes[-1]["routing_key"], "compras.recebimentos.retry.1")
        self.assertEqual(canal.publicacoes[-1]["properties"].headers["x-tentativas"], 1)

        # Tentativas esgotadas (x-tentativas == 5 -> DLQ).
        props_5 = types.SimpleNamespace(headers={"x-tentativas": 5}, message_id="m1", correlation_id="c1", type="EntregaRecebida")
        res = consumidor.tratar_entrega(canal, types.SimpleNamespace(delivery_tag=12), props_5, corpo)
        self.assertEqual(res, "DLQ")
        self.assertEqual(canal.publicacoes[-1]["routing_key"], "compras.recebimentos.dlq")
        self.assertEqual(canal.publicacoes[-1]["properties"].headers["x-tipo-erro"], "TENTATIVAS_ESGOTADAS")

    def test_topologia_declarada_com_5_filas_retry_e_dlq(self):
        canal = _CanalFalso()
        mensageria.declarar_topologia_fila(
            canal,
            "compras.projecao",
            [(outbox.EXCHANGE_EVENTOS, "compras.*")],
        )
        nomes_filas = [nome for nome, _ in canal.filas]
        self.assertIn("compras.projecao", nomes_filas)
        self.assertIn("compras.projecao.dlq", nomes_filas)
        for i in range(1, 6):
            self.assertIn(f"compras.projecao.retry.{i}", nomes_filas)

    def test_arquivos_compartilhados_identicos_nos_quatro_servicos(self):
        arquivos = (
            "app/config.py",
            "app/outbox.py",
            "app/mensageria.py",
            "migrations/20261201_0200_outbox_inbox.sql",
        )
        for rel in arquivos:
            ref = hashlib.sha256((RAIZ / "servicos" / "compras" / rel).read_bytes()).hexdigest()
            for servico in ("editais", "ofertas", "entregas"):
                atual = hashlib.sha256((RAIZ / "servicos" / servico / rel).read_bytes()).hexdigest()
                self.assertEqual(atual, ref, f"Divergência em servicos/{servico}/{rel}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
