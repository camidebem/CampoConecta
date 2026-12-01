"""Chains do LangChain usadas pelo assistente.

    roteador:        pergunta -> prompt com exemplos -> ChatOllama (JSON) -> {"ferramenta", "produto"}
    retriever:       pergunta -> embedding (bge-m3) -> busca no pgvector -> k trechos
    gerar_rag:       {contexto numerado, pergunta} -> prompt -> ChatOllama -> texto
    gerar_com_dados: {dados da tool, pergunta} -> prompt -> ChatOllama -> texto
    sem_recuperacao: pergunta -> prompt -> ChatOllama -> texto (só para a avaliação do RAG, C-11)

A orquestração (cache, resiliência e fallback) fica em assistente.py: cada etapa que
chama o modelo é invocada separadamente, para que uma falha na geração ainda permita
responder com os trechos já recuperados.
"""

import re
from dataclasses import dataclass

from langchain_core.documents import Document
from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable
from langchain_ollama import ChatOllama

from .base_vetorial import RetrieverPgvector
from .config import Config
from .embeddings import EmbeddingsOllama

PRIORIDADE = {1: "lei", 2: "norma do FNDE", 3: "guia orientativo"}

INSTRUCOES_RAG = """Você é o assistente do CampoConecta e ajuda agricultores familiares a participar \
das chamadas públicas do PNAE (Programa Nacional de Alimentação Escolar).
Responda em português do Brasil, de forma clara e curta (no máximo 5 frases), para alguém sem formação jurídica.
Use SOMENTE as informações do contexto abaixo e SEMPRE indique entre colchetes as fontes usadas, como [1] ou [2].
Se o contexto não tiver a resposta, diga que não encontrou essa informação nos documentos do PNAE \
e sugira procurar a prefeitura ou a entidade de assistência técnica. Não invente números, prazos nem regras.
Alguns trechos são MODELOS de documento com campos em branco (por exemplo "xxxx" ou "____"): nesse caso, \
explique que esse valor é definido em cada edital ou contrato e NUNCA preencha o campo com um número.
Quando as fontes divergirem, siga a de maior hierarquia (lei acima de norma do FNDE, norma acima de guia) \
e respeite as observações de vigência."""

INSTRUCOES_DADOS = """Você é o assistente do CampoConecta e ajuda agricultores familiares a encontrar \
oportunidades de venda para a alimentação escolar.
Responda em português do Brasil, de forma clara e curta, usando SOMENTE os dados do sistema abaixo \
(editais abertos agora). Cite o título do edital, o alimento, a quantidade que falta comprar, a escola e o prazo.
Se não houver edital aberto, diga isso e sugira cadastrar as ofertas no CampoConecta para ser avisado."""

INSTRUCOES_SEM_RECUPERACAO = """Você é o assistente do CampoConecta e ajuda agricultores familiares a participar \
das chamadas públicas do PNAE. Responda em português do Brasil, de forma clara e curta (no máximo 5 frases)."""

INSTRUCOES_ROTEADOR = """Classifique a pergunta de um agricultor familiar e responda APENAS com JSON \
{{"ferramenta": true|false, "produto": "<alimento>"|null}}.
ferramenta=true quando a pessoa quer saber de editais, chamadas públicas ou oportunidades de venda que estão \
ABERTAS agora no sistema, onde vender, ou se há procura/demanda por um alimento.
ferramenta=false quando é dúvida sobre regras, documentos, prazos, valores ou o funcionamento do PNAE \
(inclusive "como funciona a chamada pública").
produto: o alimento citado, no singular e com inicial maiúscula; null se não houver.
Exemplos:
"Tem edital aberto para arroz?" -> {{"ferramenta": true, "produto": "Arroz"}}
"Onde posso vender minhas bananas?" -> {{"ferramenta": true, "produto": "Banana"}}
"Tem procura de alface em alguma escola?" -> {{"ferramenta": true, "produto": "Alface"}}
"Quais chamadas estão abertas?" -> {{"ferramenta": true, "produto": null}}
"Como funciona a chamada pública?" -> {{"ferramenta": false, "produto": null}}
"Qual o limite de venda por ano?" -> {{"ferramenta": false, "produto": null}}
"Preciso de DAP para vender?" -> {{"ferramenta": false, "produto": null}}"""


# Campos em branco dos MODELOS de documento (ex.: "até xxxx dias", "R$ ____"). Na avaliação (C-11),
# o modelo de 3B parâmetros preenchia "xxxx" com um número inventado mesmo com a instrução no prompt.
# Trocar o campo por um texto explícito antes de enviar o trecho resolve na origem.
CAMPO_EM_BRANCO = re.compile(r"\b[xX]{3,}\b|_{3,}")


def formatar_contexto(documentos: list[Document]) -> str:
    blocos = []
    for i, d in enumerate(documentos, start=1):
        m = d.metadata
        cabecalho = f"[{i}] {m['titulo']} ({PRIORIDADE[m['prioridade']]})"
        if m.get("observacao"):
            cabecalho += f"\nObservação de vigência: {m['observacao']}"
        texto = CAMPO_EM_BRANCO.sub("[valor definido em cada contrato]", d.page_content)
        blocos.append(f"{cabecalho}\n{texto}")
    return "\n\n---\n\n".join(blocos)


def fontes(documentos: list[Document]) -> list[dict]:
    return [
        {
            "indice": i,
            "documento": d.metadata["titulo"],
            "fonte": d.metadata["fonte"],
            "similaridade": d.metadata["similaridade"],
            "trecho": d.page_content[:300] + ("..." if len(d.page_content) > 300 else ""),
        }
        for i, d in enumerate(documentos, start=1)
    ]


@dataclass
class Chains:
    roteador: Runnable
    retriever: RetrieverPgvector
    gerar_rag: Runnable
    gerar_com_dados: Runnable
    sem_recuperacao: Runnable


def criar_chains(config: Config, k: int = 4) -> Chains:
    def llm(**opcoes) -> ChatOllama:
        return ChatOllama(base_url=config.ollama_url, model=config.modelo, keep_alive="30m", **opcoes)

    # Timeouts por etapa (client_kwargs vai para o cliente HTTP do Ollama).
    gerador = llm(temperature=0.1, num_predict=400, num_ctx=4096, client_kwargs={"timeout": 30})
    classificador = llm(temperature=0, num_predict=40, format="json", client_kwargs={"timeout": 8})
    # As chains de geração devolvem a mensagem inteira (AIMessage), e não só o texto:
    # ela traz a contagem de tokens de entrada e saída usada na análise de custo (C-12).

    prompt_rag = ChatPromptTemplate.from_messages([
        ("system", INSTRUCOES_RAG), ("human", "Contexto:\n{contexto}\n\nPergunta: {pergunta}")])
    prompt_dados = ChatPromptTemplate.from_messages([
        ("system", INSTRUCOES_DADOS), ("human", "Dados do sistema:\n{dados}\n\nPergunta: {pergunta}")])
    prompt_sem = ChatPromptTemplate.from_messages([
        ("system", INSTRUCOES_SEM_RECUPERACAO), ("human", "{pergunta}")])
    prompt_roteador = ChatPromptTemplate.from_messages([
        ("system", INSTRUCOES_ROTEADOR), ("human", "{pergunta}")])

    return Chains(
        roteador=prompt_roteador | classificador | JsonOutputParser(),
        retriever=RetrieverPgvector(embeddings=EmbeddingsOllama(config), k=k),
        gerar_rag=prompt_rag | gerador,
        gerar_com_dados=prompt_dados | gerador,
        sem_recuperacao=prompt_sem | gerador,
    )
