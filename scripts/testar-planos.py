"""Testes unitários do algoritmo determinístico de alocação e validações de plano (J-03).

Executa localmente sem exigir Docker/PostgreSQL:
    python3 scripts/testar-planos.py
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib
from pathlib import Path
import sys
import unittest
import uuid


RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "servicos" / "compras"))

alocacao = importlib.import_module("app.alocacao")
modelos = importlib.import_module("app.modelos")


class TestePlanosAlocacao(unittest.TestCase):
    def test_estrategia_preco_e_desempate_por_uuid(self):
        t0 = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)
        item_id = uuid.uuid4()
        oferta_a = uuid.uuid4()
        oferta_b = uuid.uuid4()
        oferta_c = uuid.uuid4()

        # UUIDs ordenados explicitamente para garantir determinismo no empate.
        u1 = uuid.UUID("00000000-0000-4000-8000-000000000001")
        u2 = uuid.UUID("00000000-0000-4000-8000-000000000002")
        u3 = uuid.UUID("00000000-0000-4000-8000-000000000003")

        edital = {
            "criterios": [
                {"codigo": "PRECO_UNITARIO", "ordem": "ASC", "parametros": {}},
                {"codigo": "ORDEM_ENVIO", "ordem": "ASC", "parametros": {}},
            ],
            "itens": [
                {
                    "id": str(item_id),
                    "produto": "Arroz",
                    "quantidade": {"valor": "100.00", "unidade": "kg"},
                    "saldo": {"valor": "100.00", "unidade": "kg"},
                }
            ],
        }
        propostas = [
            {
                "id": u3, "item_edital_id": item_id, "oferta_id": oferta_c,
                "quantidade": Decimal("60.00"), "unidade": "kg",
                "preco_unitario": Decimal("4.00"), "criado_em": t0 + timedelta(minutes=1),
            },
            {
                "id": u2, "item_edital_id": item_id, "oferta_id": oferta_b,
                "quantidade": Decimal("50.00"), "unidade": "kg",
                "preco_unitario": Decimal("4.00"), "criado_em": t0 + timedelta(minutes=1),
            },
            {
                "id": u1, "item_edital_id": item_id, "oferta_id": oferta_a,
                "quantidade": Decimal("80.00"), "unidade": "kg",
                "preco_unitario": Decimal("5.00"), "criado_em": t0,
            },
        ]
        ofertas = {
            oferta_a: {"ativa": True, "produto": "Arroz", "quantidadeDisponivel": {"valor": "100.00", "unidade": "kg"}},
            oferta_b: {"ativa": True, "produto": "Arroz", "quantidadeDisponivel": {"valor": "50.00", "unidade": "kg"}},
            oferta_c: {"ativa": True, "produto": "Arroz", "quantidadeDisponivel": {"valor": "30.00", "unidade": "kg"}},
        }

        sugeridos = alocacao.sugerir_alocacoes(edital, propostas, {}, ofertas)
        # Empate em preço (4.00) e tempo (t0+1): u2 vem antes de u3; oferta_c limita u3 a 30 kg; u1 completa 20 kg.
        self.assertEqual(
            [(s["proposta_id"], s["quantidade"]) for s in sugeridos],
            [
                (u2, Decimal("50.00")),
                (u3, Decimal("30.00")),
                (u1, Decimal("20.00")),
            ],
        )

    def test_respeita_saldo_ja_homologado_em_planos_anteriores(self):
        t0 = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)
        item_id = uuid.uuid4()
        oferta_id = uuid.uuid4()
        prop_id = uuid.uuid4()
        edital = {
            "criterios": [{"codigo": "ORDEM_ENVIO", "ordem": "ASC", "parametros": {}}],
            "itens": [{"id": str(item_id), "produto": "Feijao", "quantidade": {"valor": "100.00", "unidade": "kg"}, "saldo": {"valor": "100.00", "unidade": "kg"}}],
        }
        propostas = [{
            "id": prop_id, "item_edital_id": item_id, "oferta_id": oferta_id,
            "quantidade": Decimal("80.00"), "unidade": "kg",
            "preco_unitario": Decimal("7.00"), "criado_em": t0,
        }]
        ofertas = {oferta_id: {"ativa": True, "produto": "Feijao", "quantidadeDisponivel": {"valor": "100.00", "unidade": "kg"}}}

        sugeridos = alocacao.sugerir_alocacoes(edital, propostas, {prop_id: Decimal("65.00")}, ofertas)
        self.assertEqual(len(sugeridos), 1)
        self.assertEqual(sugeridos[0]["quantidade"], Decimal("15.00"))

    def test_validacao_ajuste_plano_oneof(self):
        pid = uuid.uuid4()
        with self.assertRaises(ValueError):
            modelos.PlanoAjuste(versao=1, itens=[{"id": pid}])
        with self.assertRaises(ValueError):
            modelos.PlanoAjuste(
                versao=1,
                itens=[{"id": pid, "quantidade": {"valor": "10.00", "unidade": "kg"}, "excluir": True}],
            )
        with self.assertRaises(ValueError):
            modelos.PlanoAjuste(versao=1, itens=[{"id": pid, "excluir": True}, {"id": pid, "excluir": True}])

        ok = modelos.PlanoAjuste(versao=1, itens=[{"id": pid, "excluir": True}])
        self.assertTrue(ok.itens[0].excluir)


if __name__ == "__main__":
    unittest.main(verbosity=2)
