"""Configuração lida apenas de variáveis de ambiente (nada fixo no código)."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    servico: str
    database_url: str
    pool_min: int
    pool_max: int
    log_level: str
    # Ollama: servidor de modelos locais e os dois modelos usados.
    ollama_url: str
    modelo: str
    modelo_embeddings: str
    # Serviços consultados pela tool (dados reais do sistema).
    editais_url: str
    ofertas_url: str


def carregar() -> Config:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("Variável de ambiente DATABASE_URL não definida.")
    return Config(
        servico=os.environ.get("SERVICE_NAME", "assistente"),
        database_url=database_url,
        pool_min=int(os.environ.get("DB_POOL_MIN", "1")),
        pool_max=int(os.environ.get("DB_POOL_MAX", "5")),
        log_level=os.environ.get("LOG_LEVEL", "INFO"),
        ollama_url=os.environ.get("OLLAMA_URL", "http://ollama:11434"),
        modelo=os.environ.get("OLLAMA_MODELO", "qwen2.5:3b"),
        modelo_embeddings=os.environ.get("OLLAMA_MODELO_EMBEDDINGS", "bge-m3"),
        editais_url=os.environ.get("EDITAIS_URL", "http://editais:8000"),
        ofertas_url=os.environ.get("OFERTAS_URL", "http://ofertas:8000"),
    )
