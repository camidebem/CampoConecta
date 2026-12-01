"""Testes unitários do fluxo de recebimento e liberação de pagamento (J-10).

Executa localmente sem exigir Docker/PostgreSQL:
    python3 scripts/testar-recebimento-pagamento.py
"""

from datetime import datetime, timezone
from decimal import Decimal
import importlib
from pathlib import Path
import sys
import types
import unittest
import uuid


RAIZ = Path(__file__).resolve().parent.parent


def _instalar_stubs() -> None:
    if "pika" not in sys.modules:
        pika_mod = types.ModuleType("pika")
        pika_mod.BasicProperties = lambda **kw: types.SimpleNamespace(**kw)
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


_instalar_stubs()
sys.path.insert(0, str(RAIZ / "servicos" / "compras"))
recebimentos = importlib.import_module("app.recebimentos")
mensageria = importlib.import_module("app.mensageria")


class _Cursor:
    def __init__(self, rows):
        self._rows = list(rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _ConnRecebimento:
    def __init__(self, status_compra: str):
        self.compra = {
            "id": uuid.uuid4(),
            "quantidade": Decimal("12.50"),
            "preco_unitario": Decimal("4.33"),
            "moeda": "BRL",
            "status": status_compra,
            "versao": 4,
        }
        self.liberacao = None
        self.outbox = []

    def execute(self, sql: str, params=()):
        s = " ".join(sql.split())
        if s.startswith("SELECT * FROM compra WHERE id = %s"):
            return _Cursor([self.compra] if params[0] == self.compra["id"] else [])
        if s.startswith("UPDATE compra SET status = 'RECEBIDA'"):
            self.compra["status"] = "RECEBIDA"
            self.compra["versao"] += 1
            return _Cursor([{"versao": self.compra["versao"]}])
        if s.startswith("UPDATE compra SET versao = versao + 1"):
            self.compra["versao"] += 1
            return _Cursor([{"versao": self.compra["versao"]}])
        if s.startswith("INSERT INTO liberacao_pagamento"):
            if self.liberacao is not None:
                return _Cursor([])
            lid, cid, val, moeda, dt = params
            self.liberacao = {"id": lid, "compra_id": cid, "valor": val, "moeda": moeda, "liberado_em": dt}
            return _Cursor([self.liberacao])
        if s.startswith("INSERT INTO outbox"):
            self.outbox.append({"type": params[3], "aggregate_version": params[6], "payload": params[11]})
            return _Cursor([])
        raise AssertionError(f"SQL não simulado: {s}")


class TesteRecebimentoEPagamento(unittest.TestCase):
    def test_entrega_recebida_libera_pagamento_com_half_up(self):
        conn = _ConnRecebimento("CONFIRMADA")
        env = {
            "messageId": str(uuid.uuid4()),
            "correlationId": str(uuid.uuid4()),
            "payload": {
                "entregaId": str(uuid.uuid4()),
                "compraId": str(conn.compra["id"]),
                "recebidoEm": datetime.now(timezone.utc).isoformat(),
            },
        }
        recebimentos.tratar_entrega_recebida(conn, env)

        self.assertEqual(conn.compra["status"], "RECEBIDA")
        # 12.50 * 4.33 = 54.125 -> ROUND_HALF_UP = 54.13
        self.assertEqual(conn.liberacao["valor"], Decimal("54.13"))
        self.assertEqual(conn.liberacao["moeda"], "BRL")
        self.assertEqual([e["type"] for e in conn.outbox], ["CompraRecebida", "LiberacaoPagamentoRegistrada"])
        self.assertEqual([e["aggregate_version"] for e in conn.outbox], [5, 6])

        # Reprocessamento quando já está RECEBIDA não gera segunda liberação nem novos eventos.
        recebimentos.tratar_entrega_recebida(conn, env)
        self.assertEqual(len(conn.outbox), 2)

    def test_compra_pendente_dispara_erro_transitorio_para_retry(self):
        conn = _ConnRecebimento("PENDENTE")
        env = {
            "messageId": str(uuid.uuid4()),
            "correlationId": str(uuid.uuid4()),
            "payload": {
                "entregaId": str(uuid.uuid4()),
                "compraId": str(conn.compra["id"]),
                "recebidoEm": datetime.now(timezone.utc).isoformat(),
            },
        }
        with self.assertRaises(mensageria.ErroTransitorio):
            recebimentos.tratar_entrega_recebida(conn, env)
        self.assertIsNone(conn.liberacao)


if __name__ == "__main__":
    unittest.main(verbosity=2)
