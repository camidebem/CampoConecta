"""Tool do LangChain que consulta dados reais do sistema (C-08).

`editais_abertos` busca no serviço Editais os editais PUBLICADOS com itens ainda com saldo
e, quando o produtor é informado, prioriza os alimentos que ele oferta (serviço Ofertas).
O modelo decide quando usá-la (ver `rag.criar_roteador`); se o modelo estiver fora do ar,
`rota_por_palavras` decide e `texto_sem_modelo` monta a resposta direto dos dados.
"""

import re
import unicodedata
from datetime import datetime
from uuid import UUID

import httpx
from langchain_core.tools import StructuredTool

from .config import Config

# Só sinais fortes de "o que está aberto agora no sistema". "vender" sozinho não basta:
# "Quem pode vender para a merenda?" é dúvida de regra, não busca de edital.
PALAVRAS_DA_FERRAMENTA = re.compile(
    r"\b(edita(l|is)|abert[oa]s?|dispon[ií]ve(l|is) para mim|comprando|procura de|demanda de|"
    r"oportunidades?|onde (posso )?vender)\b", re.IGNORECASE)
PALAVRAS_DE_REGRA = re.compile(
    r"\b(como funciona|o que [eé]|o que significa|quem pode|limite|documentos?|prazo|percentual|quanto tempo|"
    r"preciso de|pode participar)\b", re.IGNORECASE)


def sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c))


def rota_por_palavras(pergunta: str) -> dict:
    """Fallback da decisão de rota quando o modelo não responde."""
    usar = bool(PALAVRAS_DA_FERRAMENTA.search(pergunta)) and not PALAVRAS_DE_REGRA.search(pergunta)
    return {"ferramenta": usar, "produto": None}


def _get(url: str, params: dict | None = None, timeout_s: float = 3.0) -> dict:
    resposta = httpx.get(url, params=params, timeout=timeout_s)
    resposta.raise_for_status()
    return resposta.json()


def produtos_do_produtor(config: Config, produtor_id: UUID) -> list[str]:
    """Produtos das ofertas ativas do produtor (o contrato de Ofertas filtra por produto, não por produtor)."""
    produtos, pagina = set(), 1
    while pagina <= 5:
        dados = _get(f"{config.ofertas_url}/api/v1/ofertas", {"ativa": "true", "tamanho": 50, "pagina": pagina})
        produtos |= {o["produto"] for o in dados["items"] if o["produtorId"] == str(produtor_id)}
        if pagina >= dados["paginacao"]["totalPaginas"]:
            break
        pagina += 1
    return sorted(produtos)


def consultar_editais(config: Config, produto: str | None = None, produtos_preferidos: list[str] | None = None,
                      limite: int = 5) -> list[dict]:
    """Editais publicados, com prazo futuro e itens com saldo, filtrados pelo(s) produto(s)."""
    dados = _get(f"{config.editais_url}/api/v1/editais", {"status": "PUBLICADO", "tamanho": 50})
    alvos = [sem_acento(produto)] if produto else [sem_acento(p) for p in (produtos_preferidos or [])]
    agora = datetime.now().astimezone()
    escolas: dict[str, str] = {}
    resultado = []
    for edital in dados["items"]:
        if datetime.fromisoformat(edital["prazoEntrega"]) <= agora:
            continue
        itens = []
        for item in edital["itens"]:
            if float(item["saldo"]["valor"]) <= 0:
                continue
            if alvos and not any(a in sem_acento(item["produto"]) or sem_acento(item["produto"]) in a for a in alvos):
                continue
            if item["escolaId"] not in escolas:
                try:
                    escolas[item["escolaId"]] = _get(f"{config.editais_url}/api/v1/escolas/{item['escolaId']}")["nome"]
                except httpx.HTTPError:
                    escolas[item["escolaId"]] = "escola não identificada"
            itens.append({"produto": item["produto"], "saldo": item["saldo"], "escola": escolas[item["escolaId"]]})
        if itens:
            resultado.append({"editalId": edital["id"], "titulo": edital["titulo"],
                              "prazoEntrega": edital["prazoEntrega"], "itens": itens})
        if len(resultado) >= limite:
            break
    return resultado


def texto_dos_editais(editais: list[dict]) -> str:
    """Resumo dos dados para o modelo ler (e também a resposta de fallback, sem o modelo)."""
    if not editais:
        return "Nenhum edital aberto encontrado para esse pedido."
    linhas = []
    for e in editais:
        prazo = datetime.fromisoformat(e["prazoEntrega"]).strftime("%d/%m/%Y")
        itens = "; ".join(f"{i['produto']}: falta comprar {i['saldo']['valor']} {i['saldo']['unidade']} ({i['escola']})"
                          for i in e["itens"])
        linhas.append(f"- Edital \"{e['titulo']}\", entrega até {prazo}. {itens}.")
    return "\n".join(linhas)


def texto_sem_modelo(editais: list[dict]) -> str:
    return ("O assistente está sem o modelo de linguagem no momento, mas estes são os editais abertos "
            "encontrados no CampoConecta:\n" + texto_dos_editais(editais))


def criar_ferramenta(config: Config, produtos_preferidos: list[str]) -> tuple[StructuredTool, list]:
    """Tool do LangChain. Recriada por pergunta para já conhecer os produtos do produtor.

    Devolve também a lista em que a tool guarda os editais encontrados: o texto vai para o
    modelo, e os dados estruturados voltam na resposta da API (o front monta os cartões).
    """
    encontrados: list[dict] = []

    def editais_abertos(produto: str | None = None) -> str:
        encontrados.clear()
        encontrados.extend(consultar_editais(config, produto, produtos_preferidos))
        return texto_dos_editais(encontrados)

    ferramenta = StructuredTool.from_function(
        func=editais_abertos,
        name="editais_abertos",
        description=("Consulta os editais de chamada pública do PNAE que estão ABERTOS agora no CampoConecta "
                     "(dados reais do sistema), com os alimentos que ainda faltam comprar, quantidades, escolas e prazo. "
                     "produto: alimento citado na pergunta (opcional)."),
    )
    return ferramenta, encontrados
