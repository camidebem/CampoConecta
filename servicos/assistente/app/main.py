import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import base_vetorial, db, erros, ingestao, migracoes, ollama, resiliencia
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
    # A ingestão espera o Ollama em segundo plano: o serviço já responde enquanto isso.
    ingestao.ingerir_em_segundo_plano(config)
    # Verificação ativa do LLM: abre o circuito assim que o Ollama cai e aquece na volta.
    resiliencia.monitorar(lambda: ollama.situacao(config)["status"] == "ok", lambda: ingestao.aquecer(config))
    yield
    db.fechar()


app = FastAPI(
    title="CampoConecta — Assistente do produtor",
    version="1.0.0",
    description="Dúvidas sobre as chamadas públicas do PNAE (RAG) e editais abertos (tool), com modelo local no Ollama.",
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
    """200 se o banco do serviço responde; o Ollama é informado, mas não derruba o serviço.

    O modelo é uma dependência remota falível: sem ele, o assistente continua no ar
    e responde pelo fallback (C-09). Por isso a saúde depende só do banco.
    """
    modelo = ollama.situacao(config)
    try:
        base = base_vetorial.resumo()
    except Exception:
        return JSONResponse(status_code=503, content={"status": "indisponivel", "servico": config.servico,
                                                      "banco": "falha", "llm": modelo})
    return {"status": "ok", "servico": config.servico, "banco": "ok", "llm": modelo, "baseConhecimento": base}


app.include_router(router, prefix="/api/v1")
