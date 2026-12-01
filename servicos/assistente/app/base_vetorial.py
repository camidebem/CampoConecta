"""Base vetorial no PostgreSQL com pgvector, exposta ao LangChain como retriever."""

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.retrievers import BaseRetriever

from . import db


def vetor_sql(vetor: list[float]) -> str:
    """Formato de texto aceito pelo tipo vector do pgvector: '[0.1,0.2,...]'."""
    return "[" + ",".join(f"{v:.7f}" for v in vetor) + "]"


def buscar(vetor: list[float], k: int) -> list[dict]:
    """Os k trechos mais parecidos com o vetor da pergunta (distância de cosseno)."""
    v = vetor_sql(vetor)
    with db.conexao() as conn:
        return conn.execute(
            "SELECT t.conteudo, t.ordem, d.nome, d.titulo, d.fonte_url, d.prioridade, d.observacao,"
            "       1 - (t.embedding <=> %s::vector) AS similaridade"
            "  FROM trecho t JOIN documento d ON d.id = t.documento_id"
            " ORDER BY t.embedding <=> %s::vector"
            " LIMIT %s",
            (v, v, k),
        ).fetchall()


def buscar_por_texto(pergunta: str, k: int) -> list[dict]:
    """Fallback sem embeddings: busca por palavras com o índice de texto completo em português.

    Usa OR entre as palavras (websearch_to_tsquery exigiria todas) para não voltar vazio
    em perguntas longas; o ts_rank ordena pelos trechos que têm mais palavras da pergunta.
    """
    with db.conexao() as conn:
        return conn.execute(
            "WITH q AS (SELECT replace(plainto_tsquery('portuguese', %s)::text, '&', '|')::tsquery AS consulta)"
            " SELECT t.conteudo, t.ordem, d.nome, d.titulo, d.fonte_url, d.prioridade, d.observacao,"
            "        ts_rank(to_tsvector('portuguese', t.conteudo), q.consulta) AS similaridade"
            "   FROM trecho t JOIN documento d ON d.id = t.documento_id, q"
            "  WHERE to_tsvector('portuguese', t.conteudo) @@ q.consulta"
            "  ORDER BY similaridade DESC, d.prioridade"
            "  LIMIT %s",
            (pergunta, k),
        ).fetchall()


def resumo() -> dict:
    with db.conexao(timeout=2) as conn:
        linha = conn.execute(
            "SELECT (SELECT count(*) FROM documento) AS documentos, (SELECT count(*) FROM trecho) AS trechos"
        ).fetchone()
    return {"documentos": linha["documentos"], "trechos": linha["trechos"]}


class RetrieverPgvector(BaseRetriever):
    """Retriever do LangChain sobre a tabela `trecho`: transforma a pergunta em vetor e busca os k mais próximos."""

    embeddings: Embeddings
    k: int = 4

    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun) -> list[Document]:
        linhas = buscar(self.embeddings.embed_query(query), self.k)
        return [
            Document(
                page_content=l["conteudo"],
                metadata={
                    "documento": l["nome"], "titulo": l["titulo"], "fonte": l["fonte_url"],
                    "prioridade": l["prioridade"], "observacao": l["observacao"],
                    "ordem": l["ordem"], "similaridade": round(float(l["similaridade"]), 3),
                },
            )
            for l in linhas
        ]
