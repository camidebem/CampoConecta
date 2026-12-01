"""Extrai o texto dos documentos do PNAE para a base de conhecimento do assistente.

Uso (dentro de um contêiner python descartável):
  python -I extrair.py /entrada /saida
"""

import html
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

from pypdf import PdfReader

ENTRADA, SAIDA = Path(sys.argv[1]), Path(sys.argv[2])
ACESSO = "30/11/2026"


class TextoDaLei(HTMLParser):
    """Texto do HTML do Planalto sem os trechos revogados.

    O Planalto marca redações revogadas de duas formas: com <strike> e com o estilo
    text-decoration:line-through, em qualquer nível. Por isso acompanhamos a pilha de
    elementos abertos e ignoramos tudo que estiver dentro de um elemento riscado.
    """

    VAZIOS = {"br", "img", "hr", "meta", "link", "input", "col", "wbr"}
    IGNORAR = {"strike", "s", "del", "script", "style", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.partes, self.pilha = [], []  # pilha de (tag, ignora)

    def _ignorando(self):
        return any(ignora for _, ignora in self.pilha)

    def handle_starttag(self, tag, attrs):
        if tag in ("p", "br", "div", "h1", "h2", "h3", "tr") and not self._ignorando():
            self.partes.append("\n")
        if tag in self.VAZIOS:
            return
        estilo = (dict(attrs).get("style") or "").replace(" ", "").lower()
        self.pilha.append((tag, tag in self.IGNORAR or "line-through" in estilo))

    def handle_endtag(self, tag):
        # Fecha até o último elemento com o mesmo nome (tolera HTML mal aninhado).
        for i in range(len(self.pilha) - 1, -1, -1):
            if self.pilha[i][0] == tag:
                del self.pilha[i:]
                break

    def handle_data(self, data):
        if not self._ignorando():
            self.partes.append(data)


def limpar(texto: str) -> str:
    texto = html.unescape(texto).replace("\xa0", " ")
    linhas = [re.sub(r"[ \t]+", " ", l).strip() for l in texto.splitlines()]
    texto = "\n".join(linhas)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


def pdf(caminho: Path) -> str:
    paginas = []
    for i, pagina in enumerate(PdfReader(str(caminho)).pages, start=1):
        conteudo = (pagina.extract_text() or "").strip()
        if conteudo:
            paginas.append(f"[página {i}]\n{conteudo}")
    return limpar("\n\n".join(paginas))


ANTERIOR_A_LEI = ("Documento anterior à Lei nº 15.226/2025, que, a partir de 1º/01/2026, elevou de 30% "
                  "para 45% o mínimo de compra da agricultura familiar. Onde divergir da Lei nº 11.947/2009, vale a lei.")


def gravar(nome, titulo, fonte, texto, prioridade, observacao=""):
    # prioridade: 1 = lei, 2 = norma infralegal, 3 = guia. Usada pelo assistente quando as fontes divergem.
    cabecalho = f"---\ntitulo: {titulo}\nfonte: {fonte}\nacesso: {ACESSO}\nprioridade: {prioridade}\n"
    if observacao:
        cabecalho += f"observacao: {observacao}\n"
    cabecalho += "---\n\n"
    (SAIDA / nome).write_text(cabecalho + texto + "\n", encoding="utf-8")
    print(f"{nome}: {len(texto):,} caracteres")


SAIDA.mkdir(parents=True, exist_ok=True)

leitor = TextoDaLei()
leitor.feed((ENTRADA / "lei-11947.htm").read_bytes().decode("latin-1"))
gravar("lei-11947-2009.md",
       "Lei nº 11.947, de 16 de junho de 2009 (Programa Nacional de Alimentação Escolar)",
       "https://www.planalto.gov.br/ccivil_03/_ato2007-2010/2009/lei/l11947.htm",
       limpar("".join(leitor.partes)), 1,
       "Texto compilado, com as redações revogadas removidas (inclui a Lei nº 15.226/2025).")

gravar("resolucao-fnde-06-2020.md",
       "Resolução CD/FNDE nº 6, de 8 de maio de 2020 (execução do PNAE)",
       "https://www.gov.br/fnde/pt-br/acesso-a-informacao/legislacao/resolucoes/2020/resolucao-no-6-de-08-de-maio-de-2020",
       pdf(ENTRADA / "resolucao-6-2020.pdf"), 2, ANTERIOR_A_LEI)

gravar("caderno-compras-agricultura-familiar.md",
       "Caderno de Compras da Agricultura Familiar para o PNAE (FNDE)",
       "https://www.gov.br/fnde/pt-br/acesso-a-informacao/acoes-e-programas/programas/pnae/manuais-e-cartilhas/CadernoDeComprasAF_PNAE.pdf",
       pdf(ENTRADA / "caderno-compras.pdf"), 3, ANTERIOR_A_LEI)
