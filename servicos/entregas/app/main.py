import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import db, erros, migracoes, outbox, participante, rotas_capacidades, rotas_entregas, rotas_recebimentos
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
    consumidor = participante.criar_consumidor(config.rabbitmq_url) if config.rabbitmq_url else None
    if relay is not None:
        relay.iniciar()
    if consumidor is not None:
        consumidor.iniciar()
    yield
    if consumidor is not None:
        consumidor.parar()
    if relay is not None:
        relay.parar()
    db.fechar()


app = FastAPI(
    title="CampoConecta — Serviço de Entregas",
    version="1.0.0",
    description="Capacidade logistica para recebimento de alimentos nas escolas.",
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
app.include_router(rotas_capacidades.router, prefix="/api/v1")
app.include_router(rotas_entregas.router, prefix="/api/v1")
app.include_router(rotas_recebimentos.router, prefix="/api/v1")
