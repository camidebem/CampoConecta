"""Medição de latência por etapa e de tokens (C-12), sem cache.

    docker compose exec assistente python -m app.desempenho [repeticoes]

Para cada pergunta mede separadamente: decisão de rota, embedding + busca no pgvector
(rota RAG) ou consulta à tool (rota ferramenta), e geração. Imprime um relatório em Markdown
usado em docs/parte4/04-latencia-custo.md.
"""

import statistics
import sys
import time

from . import db
from .assistente import Assistente
from .config import carregar
from .ferramentas import criar_ferramenta
from .rag import formatar_contexto

PERGUNTAS_RAG = [
    "Qual o percentual mínimo da agricultura familiar no PNAE?",
    "Quem pode vender para a alimentação escolar?",
    "Existe limite de venda por agricultor familiar por ano?",
    "Como a prefeitura define o preço dos alimentos?",
    "O que é a chamada pública?",
    "Quais documentos o grupo formal precisa apresentar?",
    "Como são escolhidos os projetos de venda vencedores?",
    "O que acontece se o agricultor não entregar os alimentos?",
]
PERGUNTAS_FERRAMENTA = [
    "Tem edital aberto para arroz?",
    "Quais chamadas estão abertas agora?",
    "Alguma escola está comprando feijão?",
    "Onde posso vender alface?",
]


def ms(inicio: float) -> float:
    return (time.perf_counter() - inicio) * 1000


def percentil(valores: list[float], p: float) -> float:
    ordenados = sorted(valores)
    return ordenados[min(len(ordenados) - 1, round(p * (len(ordenados) - 1)))]


def main():
    repeticoes = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    config = carregar()
    db.abrir(config)
    a = Assistente(config)
    etapas = {k: [] for k in ("rota", "recuperacao", "ferramenta", "geracao_rag", "geracao_ferramenta", "total_rag", "total_ferramenta")}
    tokens_entrada, tokens_saida = [], []

    # Aquecimento: não entra na conta (a partida a frio é medida à parte no documento).
    a.chains.roteador.invoke({"pergunta": "oi"})
    a.chains.retriever.invoke("aquecimento")

    for _ in range(repeticoes):
        for p in PERGUNTAS_RAG:
            t0 = time.perf_counter()
            t = time.perf_counter(); a.chains.roteador.invoke({"pergunta": p}); etapas["rota"].append(ms(t))
            t = time.perf_counter(); docs = a.chains.retriever.invoke(p); etapas["recuperacao"].append(ms(t))
            t = time.perf_counter()
            msg = a.chains.gerar_rag.invoke({"contexto": formatar_contexto(docs), "pergunta": p})
            etapas["geracao_rag"].append(ms(t))
            etapas["total_rag"].append(ms(t0))
            tokens_entrada.append(msg.usage_metadata["input_tokens"])
            tokens_saida.append(msg.usage_metadata["output_tokens"])
        for p in PERGUNTAS_FERRAMENTA:
            t0 = time.perf_counter()
            t = time.perf_counter(); rota = a.chains.roteador.invoke({"pergunta": p}); etapas["rota"].append(ms(t))
            ferramenta, _ = criar_ferramenta(config, [])
            t = time.perf_counter(); dados = ferramenta.invoke({"produto": rota.get("produto")}); etapas["ferramenta"].append(ms(t))
            t = time.perf_counter()
            msg = a.chains.gerar_com_dados.invoke({"dados": dados, "pergunta": p})
            etapas["geracao_ferramenta"].append(ms(t))
            etapas["total_ferramenta"].append(ms(t0))
            tokens_entrada.append(msg.usage_metadata["input_tokens"])
            tokens_saida.append(msg.usage_metadata["output_tokens"])

    nomes = {"rota": "Decisão de rota (modelo, JSON)", "recuperacao": "Embedding da pergunta + busca no pgvector",
             "ferramenta": "Tool: consulta aos serviços Editais/Ofertas", "geracao_rag": "Geração da resposta (RAG)",
             "geracao_ferramenta": "Geração da resposta (tool)", "total_rag": "**Total de uma pergunta RAG**",
             "total_ferramenta": "**Total de uma pergunta com tool**"}
    print(f"Amostras: {repeticoes * len(PERGUNTAS_RAG)} perguntas RAG e {repeticoes * len(PERGUNTAS_FERRAMENTA)} com tool.\n")
    print("| Etapa | Média | p50 | p95 |\n|---|---:|---:|---:|")
    for chave, valores in etapas.items():
        print(f"| {nomes[chave]} | {statistics.mean(valores):.0f} ms | {percentil(valores, .5):.0f} ms | {percentil(valores, .95):.0f} ms |")
    print(f"\nTokens por resposta: entrada média {statistics.mean(tokens_entrada):.0f} (máx {max(tokens_entrada)}), "
          f"saída média {statistics.mean(tokens_saida):.0f} (máx {max(tokens_saida)}).")
    db.fechar()


if __name__ == "__main__":
    main()
