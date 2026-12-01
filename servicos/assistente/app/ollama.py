"""Consulta ao servidor de modelos (Ollama).

Nesta etapa, só a verificação de disponibilidade usada pelo /health.
A geração, os embeddings e a resiliência (timeout, retry, cache, fallback,
circuit breaker) entram com o RAG (C-07) e a resiliência (C-09).
"""

import httpx

from .config import Config


def situacao(config: Config, timeout_s: float = 2.0) -> dict:
    """Diz se o Ollama responde e se os dois modelos configurados já foram baixados."""
    try:
        resposta = httpx.get(f"{config.ollama_url}/api/tags", timeout=timeout_s)
        resposta.raise_for_status()
    except httpx.HTTPError:
        return {"status": "indisponivel", "modelo": config.modelo, "modeloEmbeddings": config.modelo_embeddings}

    baixados = {m["name"] for m in resposta.json().get("models", [])}

    def pronto(nome: str) -> bool:
        return nome in baixados or f"{nome}:latest" in baixados

    return {
        "status": "ok" if pronto(config.modelo) and pronto(config.modelo_embeddings) else "baixando_modelos",
        "modelo": config.modelo,
        "modeloEmbeddings": config.modelo_embeddings,
    }
