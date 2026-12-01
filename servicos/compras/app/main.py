import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import db, erros, migracoes, outbox, projecao, recebimentos, rotas_consultas, rotas_pagamentos, rotas_planos, rotas_saga, saga
from .config import carregar
from .rotas import router

config = carregar()
logging.basicConfig(
    level=config.log_level,
    format=f"%(asctime)s %(levelname)s [{config.servico}] %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    migracoes.aplicar(config.database_url)
    db.abrir(config)
    relay = (
        outbox.RelayOutbox(
            config.rabbitmq_url,
            intervalo_s=config.outbox_intervalo_s,
            tamanho_lote=config.outbox_lote,
        )
        if config.rabbitmq_url
        else None
    )
    consumidor_saga = saga.criar_consumidor(config.rabbitmq_url) if config.rabbitmq_url else None
    consumidor_recebimentos = recebimentos.criar_consumidor(config.rabbitmq_url) if config.rabbitmq_url else None
    # CQRS (C-05): projetor do acompanhamento, no mesmo consumidor reutilizável e inbox de Compras.
    consumidor_projecao = projecao.criar_consumidor(config.rabbitmq_url) if config.rabbitmq_url else None
    monitor_timeouts = saga.MonitorTimeoutsSaga() if config.rabbitmq_url else None
    if relay is not None:
        relay.iniciar()
    if consumidor_saga is not None:
        consumidor_saga.iniciar()
    if consumidor_recebimentos is not None:
        consumidor_recebimentos.iniciar()
    if consumidor_projecao is not None:
        consumidor_projecao.iniciar()
    if monitor_timeouts is not None:
        monitor_timeouts.iniciar()
    yield
    if monitor_timeouts is not None:
        monitor_timeouts.parar()
    if consumidor_recebimentos is not None:
        consumidor_recebimentos.parar()
    if consumidor_projecao is not None:
        consumidor_projecao.parar()
    if consumidor_saga is not None:
        consumidor_saga.parar()
    if relay is not None:
        relay.parar()
    db.fechar()


app = FastAPI(
    title="CampoConecta — Serviço de Compras",
    version="1.0.0",
    description="Propostas de fornecimento para editais da agricultura familiar.",
    lifespan=lifespan,
)
erros.registrar(app)


@app.middleware("http")
async def correlacao(request: Request, call_next):
    """Propaga X-Correlation-Id (UUID válido) ou gera um novo."""
    try:
        cid = str(uuid.UUID(request.headers.get("x-correlation-id", "")))
    except ValueError:
        cid = str(uuid.uuid4())
    request.state.correlation_id = cid
    resposta = await call_next(request)
    resposta.headers["X-Correlation-Id"] = cid
    return resposta


@app.get("/health", tags=["operação"])
def health():
    """200 se o banco do serviço responde; 503 caso contrário."""
    try:
        with db.conexao(timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception:
        return JSONResponse(status_code=503,
                            content={"status": "indisponivel", "servico": config.servico, "banco": "falha"})
    return {"status": "ok", "servico": config.servico, "banco": "ok"}


app.include_router(router, prefix="/api/v1")
app.include_router(rotas_consultas.router, prefix="/api/v1")
app.include_router(rotas_planos.router, prefix="/api/v1")
app.include_router(rotas_saga.router, prefix="/api/v1")
app.include_router(rotas_pagamentos.router, prefix="/api/v1")
