"""Orquestração de uma pergunta: cache, rota, tool ou RAG, e fallback em cada falha do modelo.

    pergunta -> cache? -> rota (modelo; palavras-chave se ele falhar)
                            ├─ ferramenta: tool editais_abertos (dados reais) -> modelo redige
                            │              (sem modelo: lista os editais direto dos dados)
                            └─ rag: embedding -> pgvector -> modelo responde com as fontes
                                    (sem embeddings: busca por texto; sem geração: devolve os trechos)
"""

import logging
import time
from uuid import UUID

import httpx

from . import cache, metricas
from .base_vetorial import buscar_por_texto
from .config import Config
from .erros import ErroApi
from .ferramentas import criar_ferramenta, produtos_do_produtor, rota_por_palavras, texto_sem_modelo
from .rag import Chains, criar_chains, fontes, formatar_contexto
from .resiliencia import LLMIndisponivel, chamar

log = logging.getLogger(__name__)


class Assistente:
    def __init__(self, config: Config):
        self.config = config
        self.chains: Chains = criar_chains(config)

    # ---------- etapas ----------

    def _rota(self, pergunta: str, motivos: list[str]) -> dict:
        try:
            rota = chamar("roteamento", lambda: self.chains.roteador.invoke({"pergunta": pergunta}))
            return {"ferramenta": bool(rota.get("ferramenta")), "produto": rota.get("produto") or None}
        except LLMIndisponivel as exc:
            motivos.append(exc.motivo)
            return rota_por_palavras(pergunta)

    def _gerar(self, chain, entrada: dict) -> tuple[str, dict]:
        mensagem = chamar("geracao", lambda: chain.invoke(entrada))
        uso = getattr(mensagem, "usage_metadata", None) or {}
        return mensagem.content.strip(), {"entrada": uso.get("input_tokens"), "saida": uso.get("output_tokens")}

    def _responder_com_ferramenta(self, pergunta: str, produto: str | None, produtor_id: UUID | None,
                                  motivos: list[str]) -> dict:
        produtos = []
        if produtor_id:
            try:
                produtos = produtos_do_produtor(self.config, produtor_id)
            except httpx.HTTPError:
                log.warning("Ofertas indisponível: seguindo sem os produtos do produtor.")
        ferramenta, editais = criar_ferramenta(self.config, produtos)
        try:
            dados = ferramenta.invoke({"produto": produto})
        except httpx.HTTPError:
            raise ErroApi(503, "EDITAIS_INDISPONIVEL", "Não foi possível consultar os editais agora. Tente de novo em instantes.")

        corpo = {"rota": "ferramenta", "ferramentasUsadas": ["editais_abertos"], "fontes": [], "editais": list(editais)}
        try:
            corpo["resposta"], corpo["tokens"] = self._gerar(self.chains.gerar_com_dados,
                                                             {"dados": dados, "pergunta": pergunta})
        except LLMIndisponivel as exc:
            motivos.append(exc.motivo)
            corpo["resposta"], corpo["tokens"] = texto_sem_modelo(list(editais)), {}
        return corpo

    def _responder_com_rag(self, pergunta: str, motivos: list[str]) -> dict:
        corpo = {"rota": "rag", "ferramentasUsadas": [], "editais": []}
        try:
            documentos = chamar("embedding", lambda: self.chains.retriever.invoke(pergunta))
        except LLMIndisponivel as exc:
            # Sem o modelo de embeddings: busca por palavras nos mesmos documentos.
            motivos.append(exc.motivo)
            linhas = buscar_por_texto(pergunta, 3)
            corpo["fontes"] = [{"indice": i, "documento": l["titulo"], "fonte": l["fonte_url"],
                                "similaridade": round(float(l["similaridade"]), 3),
                                "trecho": l["conteudo"][:300] + "..."} for i, l in enumerate(linhas, start=1)]
            corpo["resposta"], corpo["tokens"] = self._sem_modelo(corpo["fontes"]), {}
            return corpo

        corpo["fontes"] = fontes(documentos)
        try:
            corpo["resposta"], corpo["tokens"] = self._gerar(
                self.chains.gerar_rag, {"contexto": formatar_contexto(documentos), "pergunta": pergunta})
        except LLMIndisponivel as exc:
            # Sem o modelo de geração: os trechos recuperados já respondem boa parte das dúvidas.
            motivos.append(exc.motivo)
            corpo["resposta"], corpo["tokens"] = self._sem_modelo(corpo["fontes"][:3]), {}
        return corpo

    @staticmethod
    def _sem_modelo(trechos: list[dict]) -> str:
        if not trechos:
            return ("O assistente está sem o modelo de linguagem no momento e não encontrou trechos relacionados. "
                    "Tente de novo em alguns minutos ou procure a prefeitura.")
        partes = [f"[{f['indice']}] {f['documento']}: \"{f['trecho']}\"" for f in trechos]
        return ("O assistente está sem o modelo de linguagem no momento. Estes são os trechos dos documentos "
                "oficiais mais relacionados à sua pergunta:\n" + "\n".join(partes))

    # ---------- entrada ----------

    def responder(self, pergunta: str, produtor_id: UUID | None, usar_recuperacao: bool) -> dict:
        inicio = time.perf_counter()
        chave = cache.chave(pergunta, usar_recuperacao, produtor_id)

        guardada = cache.obter(chave)
        if guardada:
            corpo = guardada | {"usouCache": True, "latenciaMs": round((time.perf_counter() - inicio) * 1000)}
            metricas.registrar(corpo["rota"], True, False, None, corpo["latenciaMs"], None, None)
            return corpo

        motivos: list[str] = []
        if not usar_recuperacao:
            # Modo da avaliação (C-11): o modelo responde só com o que "sabe". Sem fallback.
            try:
                texto, tokens = self._gerar(self.chains.sem_recuperacao, {"pergunta": pergunta})
            except LLMIndisponivel:
                raise ErroApi(503, "LLM_INDISPONIVEL", "O modelo está indisponível; o modo sem recuperação não tem fallback.")
            corpo = {"rota": "sem_recuperacao", "resposta": texto, "tokens": tokens,
                     "fontes": [], "editais": [], "ferramentasUsadas": []}
        else:
            rota = self._rota(pergunta, motivos)
            corpo = (self._responder_com_ferramenta(pergunta, rota["produto"], produtor_id, motivos)
                     if rota["ferramenta"] else self._responder_com_rag(pergunta, motivos))

        # Fallback quando a resposta final não veio do modelo; uma rota decidida por palavras-chave
        # com resposta gerada normalmente não é fallback da resposta (fica só registrada no motivo).
        usou_fallback = bool(motivos) and not corpo.get("tokens")
        corpo |= {
            "usouRecuperacao": usar_recuperacao,
            "usouCache": False,
            "usouFallback": usou_fallback,
            "motivoFallback": "; ".join(motivos) or None,
            "modelo": self.config.modelo,
        }
        if not motivos:
            cache.guardar(chave, corpo["rota"], corpo)
        corpo["latenciaMs"] = round((time.perf_counter() - inicio) * 1000)
        tokens = corpo.get("tokens") or {}
        metricas.registrar(corpo["rota"], False, usou_fallback, corpo["motivoFallback"], corpo["latenciaMs"],
                           tokens.get("entrada"), tokens.get("saida"))
        return corpo
