"""API do assistente (contrato em docs/parte4/02-assistente-rag.md, seção 5).

POST /perguntas   pergunta ao assistente: RAG sobre os documentos do PNAE ou tool de editais abertos
GET  /metricas    indicadores: perguntas, latência, cache, fallback e estado do circuito do LLM
"""

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from . import base_vetorial, metricas
from .assistente import Assistente
from .config import carregar

router = APIRouter(tags=["assistente"])
ASSISTENTE = Assistente(carregar())


class Pergunta(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pergunta: str = Field(min_length=3, max_length=500)
    # Produtor autenticado (repassado pelo BFF): a tool prioriza os alimentos que ele oferta.
    produtorId: UUID | None = None
    # false = o modelo responde sem consultar a base nem a tool (avaliação do RAG, C-11).
    usarRecuperacao: bool = True


@router.post("/perguntas")
def perguntar(dados: Pergunta):
    return ASSISTENTE.responder(dados.pergunta, dados.produtorId, dados.usarRecuperacao)


@router.get("/metricas")
def obter_metricas():
    return metricas.resumo() | {"baseConhecimento": base_vetorial.resumo()}
