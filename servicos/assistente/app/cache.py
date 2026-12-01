"""Cache das respostas por chave (C-09).

Mesma pergunta (normalizada), mesmo modo e mesmo produtor devolvem a resposta guardada,
sem chamar o modelo. A validade depende da rota:
- rag e sem_recuperacao: 24 h (os documentos mudam pouco; a reingestão limpa o cache do rag);
- ferramenta: 60 s (editais abrem, fecham e têm o saldo alterado pela SAGA).
Respostas de fallback não entram no cache: quando o modelo voltar, a próxima pergunta já sai completa.
"""

import hashlib
import re
from datetime import timedelta
from uuid import UUID

from psycopg.types.json import Jsonb

from . import db

VALIDADE = {"rag": timedelta(hours=24), "sem_recuperacao": timedelta(hours=24), "ferramenta": timedelta(seconds=60)}


def chave(pergunta: str, usar_recuperacao: bool, produtor_id: UUID | None) -> str:
    normalizada = re.sub(r"\s+", " ", pergunta.strip().lower()).rstrip("?!. ")
    return hashlib.sha256(f"{usar_recuperacao}|{produtor_id}|{normalizada}".encode()).hexdigest()


def obter(chave_: str) -> dict | None:
    with db.conexao() as conn:
        linha = conn.execute(
            "UPDATE cache_resposta SET acertos = acertos + 1 WHERE chave = %s AND expira_em > now() RETURNING resposta",
            (chave_,),
        ).fetchone()
    return linha["resposta"] if linha else None


def guardar(chave_: str, rota: str, resposta: dict) -> None:
    with db.conexao() as conn:
        conn.execute(
            "INSERT INTO cache_resposta (chave, rota, resposta, expira_em) VALUES (%s, %s, %s, now() + %s)"
            " ON CONFLICT (chave) DO UPDATE SET resposta = EXCLUDED.resposta, rota = EXCLUDED.rota,"
            "   criado_em = now(), expira_em = EXCLUDED.expira_em, acertos = 0",
            (chave_, rota, Jsonb(resposta), VALIDADE[rota]),
        )


def limpar_rag() -> int:
    """Chamado quando a base de conhecimento muda: as respostas antigas do RAG deixam de valer."""
    with db.conexao() as conn:
        return conn.execute("DELETE FROM cache_resposta WHERE rota = 'rag'").rowcount
