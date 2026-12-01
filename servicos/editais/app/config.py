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
    rabbitmq_url: str | None = None
    outbox_intervalo_s: float = 0.5
    outbox_lote: int = 100


def carregar() -> Config:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("Variável de ambiente DATABASE_URL não definida.")
    return Config(
        servico=os.environ.get("SERVICE_NAME", "servico"),
        database_url=database_url,
        pool_min=int(os.environ.get("DB_POOL_MIN", "1")),
        pool_max=int(os.environ.get("DB_POOL_MAX", "5")),
        log_level=os.environ.get("LOG_LEVEL", "INFO"),
        rabbitmq_url=os.environ.get("RABBITMQ_URL") or None,
        outbox_intervalo_s=float(os.environ.get("OUTBOX_POLL_INTERVAL", "0.5")),
        outbox_lote=int(os.environ.get("OUTBOX_BATCH_SIZE", "100")),
    )
