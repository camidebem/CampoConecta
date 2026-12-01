"""Registro de cada pergunta e indicadores do assistente (C-10, base da análise do C-12)."""

from . import db
from .resiliencia import CIRCUITO


def registrar(rota: str, usou_cache: bool, usou_fallback: bool, motivo_fallback: str | None,
              latencia_ms: int, tokens_entrada: int | None, tokens_saida: int | None) -> None:
    with db.conexao() as conn:
        conn.execute(
            "INSERT INTO registro_pergunta (rota, usou_cache, usou_fallback, motivo_fallback, latencia_ms,"
            " tokens_entrada, tokens_saida) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (rota, usou_cache, usou_fallback, motivo_fallback, latencia_ms, tokens_entrada, tokens_saida),
        )


def resumo() -> dict:
    with db.conexao() as conn:
        g = conn.execute(
            """
            SELECT count(*)                                              AS total,
                   count(*) FILTER (WHERE usou_cache)                    AS cache,
                   count(*) FILTER (WHERE usou_fallback)                 AS fallback,
                   avg(latencia_ms)                                      AS media,
                   percentile_cont(0.5)  WITHIN GROUP (ORDER BY latencia_ms) AS p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY latencia_ms) AS p95
              FROM registro_pergunta
            """
        ).fetchone()
        # Latência das respostas que de fato passaram pelo modelo (sem cache e sem fallback).
        m = conn.execute(
            """
            SELECT count(*)                                              AS total,
                   avg(latencia_ms)                                      AS media,
                   percentile_cont(0.5)  WITHIN GROUP (ORDER BY latencia_ms) AS p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY latencia_ms) AS p95,
                   avg(tokens_entrada)                                   AS tokens_entrada,
                   avg(tokens_saida)                                     AS tokens_saida
              FROM registro_pergunta
             WHERE NOT usou_cache AND NOT usou_fallback
            """
        ).fetchone()
        rotas = {l["rota"]: l["n"] for l in conn.execute(
            "SELECT rota, count(*) AS n FROM registro_pergunta GROUP BY rota")}
        cache_atual = conn.execute(
            "SELECT count(*) AS n FROM cache_resposta WHERE expira_em > now()").fetchone()["n"]

    def arred(valor):
        return round(float(valor)) if valor is not None else None

    total = g["total"]
    return {
        "perguntas": total,
        "porRota": rotas,
        "cache": {"acertos": g["cache"], "taxaAcerto": round(g["cache"] / total, 3) if total else 0,
                  "respostasGuardadas": cache_atual},
        "fallback": {"respostas": g["fallback"], "taxa": round(g["fallback"] / total, 3) if total else 0},
        "latenciaMs": {"media": arred(g["media"]), "p50": arred(g["p50"]), "p95": arred(g["p95"])},
        "latenciaModeloMs": {"respostas": m["total"], "media": arred(m["media"]), "p50": arred(m["p50"]),
                             "p95": arred(m["p95"])},
        "tokensMedios": {"entrada": arred(m["tokens_entrada"]), "saida": arred(m["tokens_saida"])},
        "circuitoLlm": CIRCUITO.situacao(),
    }
