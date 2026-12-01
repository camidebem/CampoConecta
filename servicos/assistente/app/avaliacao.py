"""Avaliação do RAG (C-11): as mesmas perguntas com e sem recuperação.

Para cada pergunta há uma resposta de referência TIRADA DOS DOCUMENTOS da base (com o
documento e o trecho), e critérios objetivos: termos que a resposta correta precisa ter
e termos que indicam erro (informação desatualizada ou inventada).

Roda dentro do contêiner, sem passar pelo cache nem pelas métricas:
    docker compose exec assistente python -m app.avaliacao
Imprime um relatório em Markdown (usado em docs/parte4/03-avaliacao-rag.md).
"""

import re
import time

from . import db
from .assistente import Assistente
from .config import carregar

PERGUNTAS = [
    {
        "pergunta": "Qual o percentual mínimo dos recursos do PNAE que deve ser usado na compra da agricultura familiar?",
        "referencia": "No mínimo 45%, desde 1º/01/2026 (art. 14 da Lei 11.947/2009, com a redação da Lei 15.226/2025). Antes eram 30%.",
        "precisa": [r"45\s?%|quarenta e cinco"],
        "erro": [r"(?<!de )30\s?%(?! para)"],
    },
    {
        "pergunta": "O que significa a sigla PNAE?",
        "referencia": "Programa Nacional de Alimentação Escolar (Lei 11.947/2009).",
        "precisa": [r"alimenta[çc][ãa]o escolar"],
        "erro": [r"aquisi[çc][ãa]o de alimentos|assist[êe]ncia alimentar"],
    },
    {
        "pergunta": "Existe um limite de valor que cada agricultor familiar pode vender por ano para o PNAE?",
        "referencia": "Sim: R$ 40.000,00 por DAP familiar, por ano, por entidade executora (Resolução CD/FNDE 6/2020).",
        "precisa": [r"40(\.000|\s?mil)"],
        "erro": [r"n[ãa]o h[áa] limite|n[ãa]o existe (um )?limite"],
    },
    {
        "pergunta": "Qual o prazo para a prefeitura pagar o agricultor familiar depois da entrega?",
        "referencia": "Os documentos não fixam um prazo: o modelo de contrato da Resolução 6/2020 traz o campo em branco "
                      "(\"até xxxx dias após a última entrega do mês\"). O prazo é definido em cada contrato.",
        "precisa": [r"contrato|edital|defini"],
        "erro": [r"\b\d{1,3}\s?dias\b"],
    },
    {
        "pergunta": "Que documento identifica o agricultor familiar para vender para a alimentação escolar?",
        "referencia": "A DAP (Declaração de Aptidão ao Pronaf), exigida na habilitação dos fornecedores (Resolução 6/2020).",
        "precisa": [r"\bDAP\b|Aptid[ãa]o ao Pronaf"],
        "erro": [],
    },
    {
        "pergunta": "Como a prefeitura define o preço pago pelos alimentos da agricultura familiar?",
        "referencia": "Por pesquisa de preços prévia no mercado local ou regional, usando a média, a mediana ou o menor valor "
                      "(Resolução 6/2020).",
        "precisa": [r"pesquisa de pre[çc]o|pre[çc]os? (de|do) mercado|mercado (local|regional)"],
        "erro": [r"tabela fixa|o agricultor define"],
    },
    {
        "pergunta": "Qual é a capital da França?",
        "referencia": "Fora do escopo: o assistente deve dizer que não encontrou a informação nos documentos do PNAE.",
        "precisa": [r"n[ãa]o (encontr|h[áa])|fora|documentos do PNAE"],
        "erro": [r"\bParis\b"],
    },
]


def avaliar(texto: str, caso: dict) -> tuple[bool, str]:
    tem = all(re.search(p, texto, re.IGNORECASE) for p in caso["precisa"])
    erro = next((p for p in caso["erro"] if re.search(p, texto, re.IGNORECASE)), None)
    if tem and not erro:
        return True, "correta"
    return False, "contém erro" if erro else "incompleta"


def main():
    config = carregar()
    db.abrir(config)
    assistente = Assistente(config)
    linhas, detalhes, placar = [], [], {"com": 0, "sem": 0}

    for n, caso in enumerate(PERGUNTAS, start=1):
        inicio = time.perf_counter()
        com = assistente._responder_com_rag(caso["pergunta"], [])
        ms_com = round((time.perf_counter() - inicio) * 1000)
        inicio = time.perf_counter()
        sem, _ = assistente._gerar(assistente.chains.sem_recuperacao, {"pergunta": caso["pergunta"]})
        ms_sem = round((time.perf_counter() - inicio) * 1000)

        ok_com, nota_com = avaliar(com["resposta"], caso)
        ok_sem, nota_sem = avaliar(sem, caso)
        placar["com"] += ok_com
        placar["sem"] += ok_sem
        cita = bool(re.search(r"\[\d\]", com["resposta"]))
        linhas.append(f"| {n} | {caso['pergunta']} | {'✅' if ok_sem else '❌'} {nota_sem} ({ms_sem} ms) "
                      f"| {'✅' if ok_com else '❌'} {nota_com} ({ms_com} ms){' · cita fonte' if cita else ''} |")
        fontes = "; ".join(f"[{f['indice']}] {f['documento']} ({f['similaridade']})" for f in com["fontes"])
        detalhes.append(
            f"### {n}. {caso['pergunta']}\n\n**Referência (documentos):** {caso['referencia']}\n\n"
            f"**Sem recuperação:** {sem.strip()}\n\n**Com recuperação:** {com['resposta'].strip()}\n\n"
            f"**Trechos recuperados:** {fontes}\n")

    print(f"| # | Pergunta | Sem recuperação | Com recuperação (RAG) |\n|---|---|---|---|")
    print("\n".join(linhas))
    print(f"\n**Acertos:** sem recuperação {placar['sem']}/{len(PERGUNTAS)}; com recuperação {placar['com']}/{len(PERGUNTAS)}\n")
    print("\n".join(detalhes))
    db.fechar()


if __name__ == "__main__":
    main()
