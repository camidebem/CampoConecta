"""Algoritmo determinístico de sugestão de plano de alocação (Strategy, ADR 0006)."""

from decimal import Decimal
from functools import cmp_to_key
from typing import Any, Callable
from uuid import UUID


def _comparar_ordem_envio(a: dict[str, Any], b: dict[str, Any]) -> int:
    ca, cb = a["criado_em"], b["criado_em"]
    return -1 if ca < cb else (1 if ca > cb else 0)


def _comparar_preco_unitario(a: dict[str, Any], b: dict[str, Any]) -> int:
    pa, pb = a["preco_unitario"], b["preco_unitario"]
    return -1 if pa < pb else (1 if pa > pb else 0)


ESTRATEGIAS: dict[str, Callable[[dict[str, Any], dict[str, Any]], int]] = {
    "ORDEM_ENVIO": _comparar_ordem_envio,
    "PRECO_UNITARIO": _comparar_preco_unitario,
}


def ordenar_propostas(propostas: list[dict[str, Any]], criterios: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ordena propostas elegíveis aplicando os critérios do edital e UUID ascendente no desempate."""

    def comparar(a: dict[str, Any], b: dict[str, Any]) -> int:
        for criterio in criterios:
            fn = ESTRATEGIAS.get(criterio["codigo"])
            if fn is None:
                continue
            res = fn(a, b)
            if res != 0:
                return -res if criterio.get("ordem") == "DESC" else res
        ua, ub = str(a["id"]), str(b["id"])
        return -1 if ua < ub else (1 if ua > ub else 0)

    return sorted(propostas, key=cmp_to_key(comparar))


def sugerir_alocacoes(
    edital: dict[str, Any],
    propostas: list[dict[str, Any]],
    homologado_por_proposta: dict[UUID, Decimal],
    ofertas_por_id: dict[UUID, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Calcula a sugestão de alocação respeitando saldo de cada item, proposta e oferta ativa."""
    criterios = edital.get("criterios", [])
    disponivel_oferta: dict[UUID, Decimal] = {}
    for oferta_id, oferta in ofertas_por_id.items():
        if oferta.get("ativa"):
            disponivel_oferta[oferta_id] = Decimal(oferta["quantidadeDisponivel"]["valor"])
        else:
            disponivel_oferta[oferta_id] = Decimal("0.00")

    propostas_por_item: dict[UUID, list[dict[str, Any]]] = {}
    for p in propostas:
        propostas_por_item.setdefault(p["item_edital_id"], []).append(p)

    sugeridos: list[dict[str, Any]] = []
    itens_edital = sorted(edital.get("itens", []), key=lambda i: i["id"])

    for item in itens_edital:
        item_id = UUID(item["id"])
        saldo_item = Decimal(item["saldo"]["valor"])
        if saldo_item <= 0:
            continue

        unidade_item = item["quantidade"]["unidade"]
        produto_item = item["produto"]
        candidatas = []
        for p in propostas_por_item.get(item_id, []):
            oferta = ofertas_por_id.get(p["oferta_id"])
            if not oferta or not oferta.get("ativa"):
                continue
            if (
                p["unidade"] != unidade_item
                or oferta.get("produto") != produto_item
                or oferta["quantidadeDisponivel"]["unidade"] != unidade_item
            ):
                continue
            restante_proposta = p["quantidade"] - homologado_por_proposta.get(p["id"], Decimal("0.00"))
            if restante_proposta <= 0:
                continue
            candidatas.append(p)

        for p in ordenar_propostas(candidatas, criterios):
            if saldo_item <= 0:
                break
            oferta_id = p["oferta_id"]
            restante_proposta = p["quantidade"] - homologado_por_proposta.get(p["id"], Decimal("0.00"))
            restante_oferta = disponivel_oferta.get(oferta_id, Decimal("0.00"))
            alocada = min(saldo_item, restante_proposta, restante_oferta)
            if alocada <= 0:
                continue

            saldo_item -= alocada
            disponivel_oferta[oferta_id] = restante_oferta - alocada
            homologado_por_proposta[p["id"]] = (
                homologado_por_proposta.get(p["id"], Decimal("0.00")) + alocada
            )
            sugeridos.append({
                "proposta_id": p["id"],
                "item_edital_id": item_id,
                "quantidade": alocada,
                "unidade": p["unidade"],
            })

    return sugeridos
