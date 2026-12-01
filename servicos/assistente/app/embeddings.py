"""Embeddings do Ollama como componente do LangChain.

Implementa a interface `Embeddings` do LangChain chamando a API do Ollama diretamente,
para controlar ONDE cada embedding roda (medições em docs/parte4/):

- Pergunta (a cada consulta): `num_gpu: 0`, no processador. A placa de vídeo fica só com
  o modelo de geração; com os dois na placa (4 GB), o Ollama trocava um pelo outro a cada
  pergunta e cada uma levava ~17 s. Assim, ~1 s.
- Documentos (só na ingestão): sem restrição. Na subida a placa está livre e a ingestão fica
  ~13x mais rápida (lei inteira: 2,6 s contra 34 s). O modelo é liberado 1 min depois, para
  devolver a placa ao modelo de geração. Sem placa NVIDIA, roda no processador.
"""

import httpx
from langchain_core.embeddings import Embeddings

from .config import Config


class EmbeddingsOllama(Embeddings):
    def __init__(self, config: Config, timeout_documentos_s: float = 120.0, timeout_pergunta_s: float = 10.0,
                 lote: int = 32):
        self.url = f"{config.ollama_url}/api/embed"
        self.modelo = config.modelo_embeddings
        self.timeout_documentos_s = timeout_documentos_s  # lote de 32 trechos no processador leva ~26 s
        self.timeout_pergunta_s = timeout_pergunta_s      # uma pergunta leva ~0,1 s
        self.lote = lote

    def _embed(self, textos: list[str], extra: dict, timeout_s: float) -> list[list[float]]:
        resposta = httpx.post(self.url, json={"model": self.modelo, "input": textos, **extra}, timeout=timeout_s)
        resposta.raise_for_status()
        return resposta.json()["embeddings"]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vetores = []
        for inicio in range(0, len(texts), self.lote):
            vetores += self._embed(texts[inicio:inicio + self.lote], {"keep_alive": "1m"}, self.timeout_documentos_s)
        return vetores

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], {"options": {"num_gpu": 0}, "keep_alive": "30m"}, self.timeout_pergunta_s)[0]
