"""Ingestão da base de conhecimento (etapa 1 do RAG).

Lê os documentos em conhecimento/*.md, divide em trechos, gera os embeddings e grava
na base vetorial. Só reprocessa um documento quando o conteúdo do arquivo muda (hash),
então pode rodar a cada subida do serviço sem custo.

Roda sozinha em segundo plano quando o serviço sobe (espera o Ollama ficar pronto)
e também pode ser chamada à mão:  python -m app.ingestao
"""

import hashlib
import logging
import threading
import time
import uuid
from pathlib import Path

import httpx
from langchain_text_splitters import RecursiveCharacterTextSplitter

from . import base_vetorial, cache, db
from .config import Config
from .embeddings import EmbeddingsOllama

log = logging.getLogger(__name__)

PASTA = Path(__file__).resolve().parent.parent / "conhecimento"
CHAVE_LOCK = 72_000_105  # só uma réplica ingere por vez

# ~1000 caracteres por trecho (cerca de um parágrafo ou um artigo de lei), com sobreposição
# para não cortar uma regra ao meio. Separadores do maior para o menor: parágrafo, linha, frase.
DIVISOR = RecursiveCharacterTextSplitter(
    chunk_size=1000, chunk_overlap=150, separators=["\n\n", "\n", ". ", " ", ""],
)


def ler(arquivo: Path) -> tuple[dict, str]:
    """Separa o cabeçalho (entre ---) do texto do documento."""
    conteudo = arquivo.read_text(encoding="utf-8")
    _, cabecalho, corpo = conteudo.split("---", 2)
    meta = {}
    for linha in cabecalho.strip().splitlines():
        chave, _, valor = linha.partition(":")
        meta[chave.strip()] = valor.strip()
    return meta, corpo.strip()


def ingerir(config: Config) -> dict:
    embeddings = EmbeddingsOllama(config)
    resultado = {"ingeridos": [], "sem_mudanca": []}
    with db.conexao() as conn:
        bloqueio = conn.execute("SELECT pg_try_advisory_lock(%s::bigint) AS ok", (CHAVE_LOCK,)).fetchone()
        conn.commit()
        if not bloqueio["ok"]:
            log.info("Outra réplica já está ingerindo a base de conhecimento.")
            return resultado
        try:
            for arquivo in sorted(PASTA.glob("*.md")):
                hash_conteudo = hashlib.sha256(arquivo.read_bytes()).hexdigest()
                atual = conn.execute("SELECT hash_conteudo FROM documento WHERE nome = %s",
                                     (arquivo.name,)).fetchone()
                if atual and atual["hash_conteudo"] == hash_conteudo:
                    resultado["sem_mudanca"].append(arquivo.name)
                    continue

                meta, texto = ler(arquivo)
                trechos = DIVISOR.split_text(texto)
                inicio = time.perf_counter()
                vetores = embeddings.embed_documents(trechos)

                # Documento e trechos trocados numa transação: nunca fica meio ingerido.
                with conn.transaction():
                    conn.execute("DELETE FROM documento WHERE nome = %s", (arquivo.name,))
                    doc_id = uuid.uuid4()
                    conn.execute(
                        "INSERT INTO documento (id, nome, titulo, fonte_url, prioridade, observacao, hash_conteudo, total_trechos)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (doc_id, arquivo.name, meta["titulo"], meta["fonte"], int(meta["prioridade"]),
                         meta.get("observacao") or None, hash_conteudo, len(trechos)),
                    )
                    with conn.cursor() as cur:
                        cur.executemany(
                            "INSERT INTO trecho (documento_id, ordem, conteudo, embedding) VALUES (%s, %s, %s, %s::vector)",
                            [(doc_id, i, t, base_vetorial.vetor_sql(v)) for i, (t, v) in enumerate(zip(trechos, vetores))],
                        )
                conn.commit()  # cada documento fica salvo assim que termina
                log.info("Ingerido %s: %d trechos em %.1f s", arquivo.name, len(trechos), time.perf_counter() - inicio)
                resultado["ingeridos"].append({"documento": arquivo.name, "trechos": len(trechos)})
        finally:
            # Desfaz só o documento que estava em andamento (os anteriores já foram confirmados)
            # e libera o lock, mesmo depois de um erro.
            conn.rollback()
            conn.execute("SELECT pg_advisory_unlock(%s::bigint)", (CHAVE_LOCK,))
            conn.commit()
    if resultado["ingeridos"]:
        # A base mudou: respostas antigas do RAG no cache deixam de valer.
        removidas = cache.limpar_rag()
        log.info("Cache do RAG limpo (%d respostas) porque a base de conhecimento mudou.", removidas)
    return resultado


def aquecer(config: Config) -> None:
    """Carrega os dois modelos já nos lugares em que as perguntas vão usá-los.

    Sem isso, a primeira pergunta depois da subida levava ~18 s (carregar o modelo de
    geração na placa e o de embeddings no processador); as seguintes, 1 a 3 s.
    """
    inicio = time.perf_counter()
    EmbeddingsOllama(config).embed_query("aquecimento")
    httpx.post(f"{config.ollama_url}/api/generate",
               json={"model": config.modelo, "prompt": "", "keep_alive": "30m"}, timeout=120).raise_for_status()
    log.info("Modelos aquecidos em %.1f s.", time.perf_counter() - inicio)


def ingerir_em_segundo_plano(config: Config, intervalo_s: float = 15.0) -> threading.Thread:
    """Tenta ingerir até o Ollama estar pronto (na primeira subida ele ainda baixa os modelos)."""

    def tentar():
        while True:
            try:
                log.info("Ingestão concluída: %s", ingerir(config))
                aquecer(config)
                return
            except httpx.HTTPError as exc:
                log.info("Ollama ainda indisponível para embeddings (%s); nova tentativa em %.0f s.", exc, intervalo_s)
            except Exception:
                log.exception("Falha na ingestão; nova tentativa em %.0f s.", intervalo_s)
            time.sleep(intervalo_s)

    t = threading.Thread(target=tentar, name="ingestao", daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    from .config import carregar

    logging.basicConfig(level="INFO")
    cfg = carregar()
    db.abrir(cfg)
    print(ingerir(cfg))
    db.fechar()
