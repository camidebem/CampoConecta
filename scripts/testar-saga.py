"""Testes de ponta a ponta da SAGA orquestrada entre Compras, Editais, Ofertas e Entregas.

Simula os 4 bancos e o transporte outbox -> consumidor em memória, validando:
1. Caminho feliz: homologação -> AlocarDemanda -> ReservarOferta -> AgendarEntrega -> CONFIRMADA;
2. Cenário de falha J-08: escola sem capacidade -> AgendamentoRejeitado -> LiberarOferta -> LiberarDemanda -> CANCELADA;
3. Idempotência por (compraId, operationId) e comando tardio após compensação.

Uso:
    python3 scripts/testar-saga.py
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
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

    if "fastapi" not in sys.modules:
        fa = types.ModuleType("fastapi")
        fa.FastAPI = object
        fa.Request = object
        fa.APIRouter = lambda **kw: types.SimpleNamespace(
            post=lambda *a, **k: (lambda f: f),
            get=lambda *a, **k: (lambda f: f),
            patch=lambda *a, **k: (lambda f: f),
        )
        fa.Header = lambda *a, **k: None
        fa.Query = lambda *a, **k: None
        res_mod = types.ModuleType("fastapi.responses")
        res_mod.JSONResponse = dict
        exc_mod = types.ModuleType("fastapi.exceptions")
        exc_mod.RequestValidationError = Exception
        sys.modules["fastapi"] = fa
        sys.modules["fastapi.responses"] = res_mod
        sys.modules["fastapi.exceptions"] = exc_mod

    if "starlette" not in sys.modules:
        st = types.ModuleType("starlette")
        st_exc = types.ModuleType("starlette.exceptions")
        st_exc.HTTPException = Exception
        sys.modules["starlette"] = st
        sys.modules["starlette.exceptions"] = st_exc


_instalar_stubs()


def _carregar_servico(nome: str):
    # Limpa módulo `app` anterior para importar o próximo serviço isolado.
    for k in list(sys.modules):
        if k == "app" or k.startswith("app."):
            del sys.modules[k]
    caminho = str(RAIZ / "servicos" / nome)
    sys.path.insert(0, caminho)
    try:
        outbox = importlib.import_module("app.outbox")
        if nome == "compras":
            mod = importlib.import_module("app.saga")
        else:
            mod = importlib.import_module("app.participante")
        return mod, outbox
    finally:
        sys.path.remove(caminho)


compras_saga, compras_outbox = _carregar_servico("compras")
editais_part, _ = _carregar_servico("editais")
ofertas_part, _ = _carregar_servico("ofertas")
entregas_part, _ = _carregar_servico("entregas")


class _Cursor:
    def __init__(self, rows):
        self._rows = list(rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _BancoCompras:
    def __init__(self):
        self.planos = {}
        self.plano_itens = []
        self.propostas = {}
        self.compras = {}
        self.sagas = {}
        self.operacoes = []
        self.outbox = []

    @contextmanager
    def conexao(self):
        yield _ConnCompras(self)


class _ConnCompras:
    def __init__(self, b: _BancoCompras):
        self.b = b

    def execute(self, sql: str, params=()):
        s = " ".join(sql.split())
        if s.startswith("SELECT * FROM plano_alocacao WHERE id = %s"):
            p = self.b.planos.get(params[0])
            return _Cursor([p] if p else [])
        if s.startswith("SELECT * FROM plano_item WHERE plano_id = %s AND status = 'PENDENTE'"):
            rows = [i for i in self.b.plano_itens if i["plano_id"] == params[0] and i["status"] == "PENDENTE"]
            return _Cursor(rows)
        if s.startswith("SELECT * FROM proposta WHERE id = ANY"):
            ids = set(params[0])
            return _Cursor([p for p in self.b.propostas.values() if p["id"] in ids])
        if s.startswith("SELECT proposta_id, COALESCE(sum(quantidade), 0)"):
            return _Cursor([])
        if s.startswith("UPDATE plano_alocacao SET status = 'HOMOLOGADO'"):
            p = self.b.planos[params[0]]
            p["status"] = "HOMOLOGADO"
            p["versao"] += 1
            return _Cursor([p])
        if s.startswith("UPDATE proposta SET status = 'ALOCADA'"):
            for pid in params[0]:
                if pid in self.b.propostas and self.b.propostas[pid]["status"] == "ENVIADA":
                    self.b.propostas[pid]["status"] = "ALOCADA"
            return _Cursor([])
        if s.startswith("INSERT INTO compra"):
            cid, piid, prop_id, eid, ieid, prid, ofid, esc_id, qtd, uni, preco, moeda, snap = params
            row = {
                "id": cid, "plano_item_id": piid, "proposta_id": prop_id, "edital_id": eid,
                "item_edital_id": ieid, "produtor_id": prid, "oferta_id": ofid, "escola_id": esc_id,
                "quantidade": qtd, "unidade": uni, "preco_unitario": preco, "moeda": moeda,
                "snapshot": snap, "status": "PENDENTE", "versao": 1,
                "criado_em": datetime.now(timezone.utc), "atualizado_em": datetime.now(timezone.utc),
            }
            self.b.compras[cid] = row
            return _Cursor([row])
        if s.startswith("UPDATE plano_item SET status = 'HOMOLOGADO'"):
            cid, iid = params
            for i in self.b.plano_itens:
                if i["id"] == iid:
                    i["status"] = "HOMOLOGADO"
                    i["compra_id"] = cid
            return _Cursor([])
        if s.startswith("INSERT INTO saga_compra"):
            sid, cid, prazo_resp, prazo_ent = params
            row = {
                "id": sid, "compra_id": cid, "estado": "EM_ANDAMENTO", "passo_atual": "ALOCAR_DEMANDA",
                "proximo_comando": "AlocarDemanda", "passos_concluidos": [], "motivo_falha": None,
                "tentativas": 0, "prazo_resposta": prazo_resp, "prazo_entrega": prazo_ent, "versao": 1,
            }
            self.b.sagas[sid] = row
            return _Cursor([row])
        if s.startswith("SELECT COALESCE(max(ordem), 0) AS m FROM saga_operacao"):
            ops = [o["ordem"] for o in self.b.operacoes if o["saga_id"] == params[0]]
            return _Cursor([{"m": max(ops) if ops else 0}])
        if s.startswith("INSERT INTO saga_operacao"):
            oid_row, sid, ordem, op_id, cmd, srv, tipo = params
            self.b.operacoes.append({
                "id": oid_row, "saga_id": sid, "ordem": ordem, "operation_id": op_id,
                "comando": cmd, "servico": srv, "tipo": tipo, "estado": "PENDENTE",
                "resposta": None, "atualizado_em": datetime.now(timezone.utc),
            })
            return _Cursor([])
        if s.startswith("SELECT pi.*, c.status AS compra_status"):
            rows = []
            for i in self.b.plano_itens:
                if i["plano_id"] == params[0]:
                    c = self.b.compras.get(i.get("compra_id"))
                    rows.append({**i, "compra_status": c["status"] if c else None})
            return _Cursor(rows)
        if s.startswith("SELECT * FROM saga_compra WHERE id = %s"):
            row = self.b.sagas.get(params[0])
            return _Cursor([row] if row else [])
        if s.startswith("SELECT * FROM compra WHERE id = %s"):
            row = self.b.compras.get(params[0])
            return _Cursor([row] if row else [])
        if s.startswith("SELECT * FROM saga_operacao WHERE saga_id = %s AND operation_id = %s"):
            rows = [o for o in self.b.operacoes if o["saga_id"] == params[0] and o["operation_id"] == params[1]]
            return _Cursor(rows)
        if s.startswith("UPDATE saga_operacao SET estado = %s"):
            est, resp, oid = params
            for o in self.b.operacoes:
                if o["id"] == oid:
                    o["estado"] = est
                    o["resposta"] = resp
            return _Cursor([])
        if s.startswith("SELECT * FROM saga_operacao WHERE saga_id = %s ORDER BY ordem"):
            rows = sorted([o for o in self.b.operacoes if o["saga_id"] == params[0]], key=lambda x: x["ordem"])
            return _Cursor(rows)
        if s.startswith("UPDATE compra SET status = %s, versao = versao + 1"):
            st, cid = params
            c = self.b.compras[cid]
            c["status"] = st
            c["versao"] += 1
            return _Cursor([{"versao": c["versao"]}])
        if s.startswith("UPDATE compra SET versao = versao + 1"):
            c = self.b.compras[params[0]]
            c["versao"] += 1
            return _Cursor([{"versao": c["versao"]}])
        if s.startswith("UPDATE saga_compra SET estado = 'EM_ANDAMENTO'"):
            etapa, cmd, passos, prazo, sid = params
            sg = self.b.sagas[sid]
            sg.update({"estado": "EM_ANDAMENTO", "passo_atual": etapa, "proximo_comando": cmd,
                       "passos_concluidos": list(passos), "prazo_resposta": prazo, "versao": sg["versao"] + 1})
            return _Cursor([])
        if s.startswith("UPDATE saga_compra SET estado = 'COMPENSANDO'"):
            etapa, cmd, passos, mot, prazo, sid = params
            sg = self.b.sagas[sid]
            sg.update({"estado": "COMPENSANDO", "passo_atual": etapa, "proximo_comando": cmd,
                       "passos_concluidos": list(passos), "motivo_falha": mot, "prazo_resposta": prazo,
                       "versao": sg["versao"] + 1})
            return _Cursor([])
        if s.startswith("UPDATE saga_compra SET estado = 'CONCLUIDA'"):
            passos, sid = params
            sg = self.b.sagas[sid]
            sg.update({"estado": "CONCLUIDA", "passo_atual": "CONCLUIDA", "proximo_comando": None,
                       "passos_concluidos": list(passos), "prazo_resposta": None, "versao": sg["versao"] + 1})
            return _Cursor([])
        if s.startswith("UPDATE saga_compra SET estado = 'CANCELADA'"):
            passos, mot, sid = params
            sg = self.b.sagas[sid]
            sg.update({"estado": "CANCELADA", "passo_atual": "CANCELADA", "proximo_comando": None,
                       "passos_concluidos": list(passos), "motivo_falha": mot, "prazo_resposta": None,
                       "versao": sg["versao"] + 1})
            return _Cursor([])
        if s.startswith("INSERT INTO outbox"):
            mid, ex, rk, tipo, sv, aid, av, cid, caus, sid, oid, payload = params
            self.b.outbox.append({
                "message_id": mid, "exchange": ex, "routing_key": rk, "type": tipo,
                "schema_version": sv, "aggregate_id": aid, "aggregate_version": av,
                "correlation_id": cid, "causation_id": caus, "saga_id": sid, "operation_id": oid,
                "payload": payload, "occurred_at": datetime.now(timezone.utc),
            })
            return _Cursor([])
        raise AssertionError(f"SQL Compras não simulado: {s}")


class _BancoEditais:
    def __init__(self):
        self.editais = {}
        self.itens = {}
        self.alocacoes = []
        self.canceladas = set()
        self.outbox = []

    def execute(self, sql: str, params=()):
        s = " ".join(sql.split())
        if s.startswith("SELECT 1 FROM operacao_cancelada"):
            return _Cursor([{"x": 1}] if (params[0], params[1]) in self.canceladas else [])
        if s.startswith("INSERT INTO operacao_cancelada"):
            self.canceladas.add((params[0], params[1]))
            return _Cursor([])
        if s.startswith("SELECT a.*, i.unidade, i.versao FROM alocacao_demanda"):
            rows = [
                {**a, "unidade": self.itens[a["item_edital_id"]]["unidade"],
                 "versao": self.itens[a["item_edital_id"]]["versao"]}
                for a in self.alocacoes if a["compra_id"] == params[0] and a["operation_id"] == params[1]
            ]
            return _Cursor(rows)
        if s.startswith("SELECT * FROM alocacao_demanda WHERE compra_id = %s AND operation_id = %s"):
            rows = [a for a in self.alocacoes if a["compra_id"] == params[0] and a["operation_id"] == params[1]]
            return _Cursor(rows)
        if s.startswith("SELECT i.id, i.unidade, i.versao, e.status AS edital_status"):
            it = self.itens.get(params[0])
            if it and it["edital_id"] == params[1]:
                return _Cursor([{**it, "edital_status": self.editais[params[1]]["status"]}])
            return _Cursor([])
        if s.startswith("UPDATE item_edital SET saldo = saldo - %s"):
            qtd, iid, qtd2 = params
            it = self.itens[iid]
            if it["saldo"] >= qtd2:
                it["saldo"] -= qtd
                it["versao"] += 1
                return _Cursor([it])
            return _Cursor([])
        if s.startswith("UPDATE item_edital SET saldo = saldo + %s"):
            qtd, iid = params
            it = self.itens[iid]
            it["saldo"] += qtd
            it["versao"] += 1
            return _Cursor([it])
        if s.startswith("INSERT INTO alocacao_demanda"):
            aid, iid, cid, oid, qtd = params
            self.alocacoes.append({
                "id": aid, "item_edital_id": iid, "compra_id": cid, "operation_id": oid,
                "quantidade": qtd, "status": "ATIVA",
            })
            return _Cursor([])
        if s.startswith("UPDATE alocacao_demanda SET status = 'LIBERADA'"):
            for a in self.alocacoes:
                if a["id"] == params[0]:
                    a["status"] = "LIBERADA"
            return _Cursor([])
        if s.startswith("INSERT INTO outbox"):
            mid, ex, rk, tipo, sv, aid, av, cid, caus, sid, oid, payload = params
            self.outbox.append({
                "message_id": mid, "exchange": ex, "routing_key": rk, "type": tipo,
                "schema_version": sv, "aggregate_id": aid, "aggregate_version": av,
                "correlation_id": cid, "causation_id": caus, "saga_id": sid, "operation_id": oid,
                "payload": payload, "occurred_at": datetime.now(timezone.utc),
            })
            return _Cursor([])
        raise AssertionError(f"SQL Editais não simulado: {s}")


class _BancoOfertas:
    def __init__(self):
        self.ofertas = {}
        self.reservas = []
        self.canceladas = set()
        self.outbox = []

    def execute(self, sql: str, params=()):
        s = " ".join(sql.split())
        if s.startswith("SELECT 1 FROM operacao_cancelada"):
            return _Cursor([{"x": 1}] if (params[0], params[1]) in self.canceladas else [])
        if s.startswith("INSERT INTO operacao_cancelada"):
            self.canceladas.add((params[0], params[1]))
            return _Cursor([])
        if s.startswith("SELECT r.*, o.unidade, o.versao FROM reserva_oferta"):
            rows = [
                {**r, "unidade": self.ofertas[r["oferta_id"]]["unidade"],
                 "versao": self.ofertas[r["oferta_id"]]["versao"]}
                for r in self.reservas if r["compra_id"] == params[0] and r["operation_id"] == params[1]
            ]
            return _Cursor(rows)
        if s.startswith("SELECT * FROM reserva_oferta WHERE compra_id = %s AND operation_id = %s"):
            rows = [r for r in self.reservas if r["compra_id"] == params[0] and r["operation_id"] == params[1]]
            return _Cursor(rows)
        if s.startswith("SELECT * FROM oferta WHERE id = %s"):
            o = self.ofertas.get(params[0])
            return _Cursor([o] if o else [])
        if s.startswith("UPDATE oferta SET quantidade_disponivel = quantidade_disponivel - %s"):
            qtd, oid, qtd2 = params
            o = self.ofertas[oid]
            if o["ativa"] and o["quantidade_disponivel"] >= qtd2:
                o["quantidade_disponivel"] -= qtd
                o["versao"] += 1
                return _Cursor([o])
            return _Cursor([])
        if s.startswith("UPDATE oferta SET quantidade_disponivel = quantidade_disponivel + %s"):
            qtd, oid = params
            o = self.ofertas[oid]
            o["quantidade_disponivel"] += qtd
            o["versao"] += 1
            return _Cursor([o])
        if s.startswith("INSERT INTO reserva_oferta"):
            rid, oid, cid, opid, qtd = params
            self.reservas.append({
                "id": rid, "oferta_id": oid, "compra_id": cid, "operation_id": opid,
                "quantidade": qtd, "status": "ATIVA",
            })
            return _Cursor([])
        if s.startswith("UPDATE reserva_oferta SET status = 'LIBERADA'"):
            for r in self.reservas:
                if r["id"] == params[0]:
                    r["status"] = "LIBERADA"
            return _Cursor([])
        if s.startswith("INSERT INTO outbox"):
            mid, ex, rk, tipo, sv, aid, av, cid, caus, sid, oid, payload = params
            self.outbox.append({
                "message_id": mid, "exchange": ex, "routing_key": rk, "type": tipo,
                "schema_version": sv, "aggregate_id": aid, "aggregate_version": av,
                "correlation_id": cid, "causation_id": caus, "saga_id": sid, "operation_id": oid,
                "payload": payload, "occurred_at": datetime.now(timezone.utc),
            })
            return _Cursor([])
        raise AssertionError(f"SQL Ofertas não simulado: {s}")


class _BancoEntregas:
    def __init__(self):
        self.capacidades = {}
        self.agendamentos = []
        self.entregas = []
        self.canceladas = set()
        self.outbox = []

    def execute(self, sql: str, params=()):
        s = " ".join(sql.split())
        if s.startswith("SELECT 1 FROM operacao_cancelada"):
            return _Cursor([{"x": 1}] if (params[0], params[1]) in self.canceladas else [])
        if s.startswith("INSERT INTO operacao_cancelada"):
            self.canceladas.add((params[0], params[1]))
            return _Cursor([])
        if s.startswith("SELECT a.id AS agendamento_id"):
            return _Cursor([])
        if s.startswith("SELECT * FROM agendamento WHERE compra_id = %s AND operation_id = %s"):
            rows = [a for a in self.agendamentos if a["compra_id"] == params[0] and a["operation_id"] == params[1]]
            return _Cursor(rows)
        if s.startswith("SELECT id FROM capacidade_logistica"):
            esc_id, inicio, fim, qtd = params
            rows = [
                c for c in self.capacidades.values()
                if c["escola_id"] == esc_id
                and c["janela_fim"] > inicio and c["janela_inicio"] < fim
                and (c["capacidade_kg"] - c["reservado_kg"]) >= qtd
            ]
            return _Cursor([{"id": c["id"]} for c in sorted(rows, key=lambda x: x["janela_inicio"])])
        if s.startswith("UPDATE capacidade_logistica SET reservado_kg = reservado_kg + %s"):
            qtd, cid, qtd2 = params
            c = self.capacidades[cid]
            if (c["capacidade_kg"] - c["reservado_kg"]) >= qtd2:
                c["reservado_kg"] += qtd
                c["versao"] += 1
                return _Cursor([c])
            return _Cursor([])
        if s.startswith("UPDATE capacidade_logistica SET reservado_kg = reservado_kg - %s"):
            qtd, cid = params
            c = self.capacidades[cid]
            c["reservado_kg"] -= qtd
            c["versao"] += 1
            return _Cursor([c])
        if s.startswith("INSERT INTO agendamento"):
            ag_id, cid, opid, cap_id, esc_id, ji, jf, qtd = params
            self.agendamentos.append({
                "id": ag_id, "compra_id": cid, "operation_id": opid, "capacidade_id": cap_id,
                "escola_id": esc_id, "janela_inicio": ji, "janela_fim": jf,
                "quantidade_kg": qtd, "status": "ATIVO",
            })
            return _Cursor([])
        if s.startswith("INSERT INTO entrega"):
            eid, cid, esc_id, pid, ag_id, ji, jf = params
            self.entregas.append({
                "id": eid, "compra_id": cid, "escola_id": esc_id, "produtor_id": pid,
                "agendamento_id": ag_id, "janela_inicio": ji, "janela_fim": jf, "status": "AGENDADA",
            })
            return _Cursor([])
        if s.startswith("INSERT INTO outbox"):
            mid, ex, rk, tipo, sv, aid, av, cid, caus, sid, oid, payload = params
            self.outbox.append({
                "message_id": mid, "exchange": ex, "routing_key": rk, "type": tipo,
                "schema_version": sv, "aggregate_id": aid, "aggregate_version": av,
                "correlation_id": cid, "causation_id": caus, "saga_id": sid, "operation_id": oid,
                "payload": payload, "occurred_at": datetime.now(timezone.utc),
            })
            return _Cursor([])
        raise AssertionError(f"SQL Entregas não simulado: {s}")


class TesteSagaPontaAPonta(unittest.TestCase):
    def _preparar_cenario(self, com_capacidade: bool):
        bc = _BancoCompras()
        be = _BancoEditais()
        bo = _BancoOfertas()
        bl = _BancoEntregas()

        agora = datetime.now(timezone.utc)
        prazo = agora + timedelta(days=3)
        pref_id = uuid.uuid4()
        escola_id = uuid.uuid4()
        edital_id = uuid.uuid4()
        item_edital_id = uuid.uuid4()
        produtor_id = uuid.uuid4()
        oferta_id = uuid.uuid4()
        proposta_id = uuid.uuid4()
        plano_id = uuid.uuid4()
        plano_item_id = uuid.uuid4()

        be.editais[edital_id] = {"id": edital_id, "status": "PUBLICADO"}
        be.itens[item_edital_id] = {
            "id": item_edital_id, "edital_id": edital_id, "unidade": "kg",
            "quantidade": Decimal("100.00"), "saldo": Decimal("100.00"), "versao": 1,
        }
        bo.ofertas[oferta_id] = {
            "id": oferta_id, "unidade": "kg", "ativa": True,
            "quantidade_disponivel": Decimal("80.00"), "versao": 1,
        }
        if com_capacidade:
            cap_id = uuid.uuid4()
            bl.capacidades[cap_id] = {
                "id": cap_id, "escola_id": escola_id,
                "janela_inicio": agora + timedelta(days=1),
                "janela_fim": agora + timedelta(days=2),
                "capacidade_kg": Decimal("200.00"), "reservado_kg": Decimal("0.00"), "versao": 1,
            }

        bc.propostas[proposta_id] = {
            "id": proposta_id, "edital_id": edital_id, "item_edital_id": item_edital_id,
            "oferta_id": oferta_id, "produtor_id": produtor_id,
            "quantidade": Decimal("40.00"), "unidade": "kg",
            "preco_unitario": Decimal("5.00"), "moeda": "BRL", "status": "ENVIADA",
            "snapshot": {
                "editalTitulo": "Edital Demo", "escolaId": str(escola_id),
                "escolaNome": "Escola Demo", "produtorNome": "Produtor Demo",
                "produto": "Arroz", "snapshotAt": agora.isoformat(),
            },
        }
        bc.planos[plano_id] = {
            "id": plano_id, "edital_id": edital_id, "prefeitura_id": pref_id,
            "gestor_id": uuid.uuid4(), "prazo_entrega": prazo,
            "criterios_snapshot": [{"codigo": "ORDEM_ENVIO", "ordem": "ASC", "parametros": {}}],
            "snapshot_at": agora, "status": "SUGERIDO", "versao": 1,
        }
        bc.plano_itens.append({
            "id": plano_item_id, "plano_id": plano_id, "proposta_id": proposta_id,
            "item_edital_id": item_edital_id, "quantidade": Decimal("40.00"),
            "unidade": "kg", "status": "PENDENTE", "compra_id": None, "ordem": 1,
        })
        return bc, be, bo, bl, plano_id, item_edital_id, oferta_id

    def _despachar_mensagens(self, bc, be, bo, bl):
        eventos_cqrs = []
        while bc.outbox or be.outbox or bo.outbox or bl.outbox:
            while bc.outbox:
                msg = bc.outbox.pop(0)
                env = compras_outbox.montar_envelope(msg)
                rk = msg["routing_key"]
                if rk == "editais.AlocarDemanda":
                    editais_part.tratar_alocar_demanda(be, env)
                elif rk == "editais.LiberarDemanda":
                    editais_part.tratar_liberar_demanda(be, env)
                elif rk == "ofertas.ReservarOferta":
                    ofertas_part.tratar_reservar_oferta(bo, env)
                elif rk == "ofertas.LiberarOferta":
                    ofertas_part.tratar_liberar_oferta(bo, env)
                elif rk == "entregas.AgendarEntrega":
                    entregas_part.tratar_agendar_entrega(bl, env)
                elif rk == "entregas.CancelarAgendamento":
                    entregas_part.tratar_cancelar_agendamento(bl, env)
                elif rk.startswith("compras."):
                    eventos_cqrs.append(env)
            for banco in (be, bo, bl):
                while banco.outbox:
                    msg = banco.outbox.pop(0)
                    env = compras_outbox.montar_envelope(msg)
                    with bc.conexao() as conn:
                        compras_saga.tratar_resposta(conn, env)
        return eventos_cqrs

    def test_caminho_feliz_confirma_compra(self):
        bc, be, bo, bl, plano_id, item_id, oferta_id = self._preparar_cenario(com_capacidade=True)
        with bc.conexao() as conn:
            compras_saga.homologar_plano(
                conn, plano_id=plano_id, versao_esperada=1, correlation_id=str(uuid.uuid4()),
            )
        eventos = self._despachar_mensagens(bc, be, bo, bl)

        compra = next(iter(bc.compras.values()))
        saga = next(iter(bc.sagas.values()))
        self.assertEqual(compra["status"], "CONFIRMADA")
        self.assertEqual(saga["estado"], "CONCLUIDA")
        self.assertEqual(be.itens[item_id]["saldo"], Decimal("60.00"))
        self.assertEqual(bo.ofertas[oferta_id]["quantidade_disponivel"], Decimal("40.00"))
        cap = next(iter(bl.capacidades.values()))
        self.assertEqual(cap["reservado_kg"], Decimal("40.00"))
        self.assertEqual(len(bl.entregas), 1)
        self.assertEqual(
            [e["type"] for e in eventos],
            ["CompraCriada", "SagaProgrediu", "SagaProgrediu", "CompraConfirmada"],
        )
        self.assertEqual([e["aggregateVersion"] for e in eventos], [1, 2, 3, 4])

    def test_falha_agendamento_compensa_oferta_e_demanda(self):
        bc, be, bo, bl, plano_id, item_id, oferta_id = self._preparar_cenario(com_capacidade=False)
        with bc.conexao() as conn:
            compras_saga.homologar_plano(
                conn, plano_id=plano_id, versao_esperada=1, correlation_id=str(uuid.uuid4()),
            )
        eventos = self._despachar_mensagens(bc, be, bo, bl)

        compra = next(iter(bc.compras.values()))
        saga = next(iter(bc.sagas.values()))
        self.assertEqual(compra["status"], "CANCELADA")
        self.assertEqual(saga["estado"], "CANCELADA")
        self.assertIn("CAPACIDADE_INDISPONIVEL", saga["motivo_falha"])
        # Saldos 100% devolvidos nos dois bancos separados.
        self.assertEqual(be.itens[item_id]["saldo"], Decimal("100.00"))
        self.assertEqual(bo.ofertas[oferta_id]["quantidade_disponivel"], Decimal("80.00"))
        self.assertEqual(be.alocacoes[0]["status"], "LIBERADA")
        self.assertEqual(bo.reservas[0]["status"], "LIBERADA")
        self.assertEqual(
            [(op["comando"], op["tipo"], op["estado"]) for op in bc.operacoes],
            [
                ("AlocarDemanda", "EXECUCAO", "CONCLUIDO"),
                ("ReservarOferta", "EXECUCAO", "CONCLUIDO"),
                ("AgendarEntrega", "EXECUCAO", "REJEITADO"),
                ("LiberarOferta", "COMPENSACAO", "CONCLUIDO"),
                ("LiberarDemanda", "COMPENSACAO", "CONCLUIDO"),
            ],
        )
        self.assertEqual(eventos[0]["type"], "CompraCriada")
        self.assertEqual(eventos[-1]["type"], "CompraCancelada")

    def test_comando_tardio_apos_compensacao_eh_rejeitado(self):
        bo = _BancoOfertas()
        oferta_id = uuid.uuid4()
        compra_id = uuid.uuid4()
        op_id = uuid.uuid4()
        bo.ofertas[oferta_id] = {
            "id": oferta_id, "unidade": "kg", "ativa": True,
            "quantidade_disponivel": Decimal("50.00"), "versao": 1,
        }
        cid = str(uuid.uuid4())
        # Compensação chega antes do comando original.
        ofertas_part.tratar_liberar_oferta(bo, {
            "messageId": str(uuid.uuid4()), "correlationId": cid, "sagaId": str(uuid.uuid4()),
            "operationId": str(uuid.uuid4()),
            "payload": {"compraId": str(compra_id), "ofertaId": str(oferta_id), "operacaoOriginalId": str(op_id)},
        })
        self.assertEqual(bo.outbox[-1]["payload"]["resultado"], "SEM_EFEITO")

        # Comando atrasado chega depois e não deve reservar produção.
        ofertas_part.tratar_reservar_oferta(bo, {
            "messageId": str(uuid.uuid4()), "correlationId": cid, "sagaId": str(uuid.uuid4()),
            "operationId": str(op_id),
            "payload": {"compraId": str(compra_id), "ofertaId": str(oferta_id),
                        "quantidade": {"valor": "10.00", "unidade": "kg"}},
        })
        self.assertEqual(bo.outbox[-1]["type"], "ReservaOfertaRejeitada")
        self.assertEqual(bo.outbox[-1]["payload"]["motivo"]["code"], "OPERACAO_CANCELADA")
        self.assertEqual(bo.ofertas[oferta_id]["quantidade_disponivel"], Decimal("50.00"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
