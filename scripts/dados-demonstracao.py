"""Dados de demonstração da Parte 4 (plano, seção 9.1).

Cria, pelas APIs dos serviços (sem SQL), tudo que cada trecho do vídeo precisa, para que
cada pessoa grave a sua parte sem depender da gravação das outras:

  - prefeitura, duas escolas e um produtor com ofertas (UUIDs para o login no front);
  - Edital A: escola COM capacidade logística e proposta enviada  -> trecho 3 (SAGA com sucesso);
  - Edital B: escola SEM capacidade e proposta enviada            -> trecho 4 (SAGA com falha);
  - Edital C: já homologado, com uma compra confirmada            -> trecho 5 (CQRS: recebimento).

Roda dentro da rede do compose (usa só a biblioteca padrão do Python). No PowerShell ou no bash:

    docker compose cp scripts/dados-demonstracao.py bff-prefeitura:/tmp/dados.py
    docker compose exec bff-prefeitura python /tmp/dados.py

Para gravar com o banco limpo (sem dados de testes antigos), zere antes só os bancos de negócio e
o RabbitMQ. NÃO use `docker compose down -v`: ele apaga também o modelo do Ollama (alguns GB) e a
base vetorial do assistente.

    docker compose down
    docker volume rm campoconecta_pg-editais-dados campoconecta_pg-ofertas-dados campoconecta_pg-compras-dados campoconecta_pg-entregas-dados campoconecta_rabbitmq-dados
    docker compose up -d --build --wait
"""

import json
import time
import uuid
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

EDITAIS, OFERTAS = "http://editais:8000/api/v1", "http://ofertas:8000/api/v1"
COMPRAS, ENTREGAS = "http://compras:8000/api/v1", "http://entregas:8000/api/v1"


def chamar(metodo, url, corpo=None, cabecalhos=None):
    h = {"Content-Type": "application/json", **(cabecalhos or {})}
    if metodo != "GET":
        h["Idempotency-Key"] = str(uuid.uuid4())
    dados = json.dumps(corpo).encode() if corpo is not None else None
    req = urllib.request.Request(url, data=dados, headers=h, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            texto = resp.read().decode()
            return resp.status, json.loads(texto) if texto else {}
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


def exigir(resultado, etapa):
    status, corpo = resultado
    if status >= 300:
        raise SystemExit(f"Falha em '{etapa}': HTTP {status} {corpo}")
    return corpo


def iso(dt):
    return dt.isoformat()


agora = datetime.now(timezone.utc)
prazo = agora + timedelta(days=30)
sufixo = str(int(time.time()))[-6:]
endereco = {"logradouro": "Rua das Flores", "numero": "100", "bairro": "Centro",
            "municipio": "Lavras", "uf": "MG", "cep": "37200000"}

print("Criando dados de demonstração...")
pref = exigir(chamar("POST", f"{EDITAIS}/prefeituras",
                     {"nome": "Prefeitura Municipal de Lavras", "cnpj": f"18244{sufixo}100"[:14].ljust(14, "0")}), "prefeitura")
gestor = {"X-Authenticated-Role": "gestor", "X-Authenticated-Institution": pref["id"],
          "X-Authenticated-Subject": "gestor-demo"}

esc_com = exigir(chamar("POST", f"{EDITAIS}/escolas",
                        {"prefeituraId": pref["id"], "nome": "Escola Municipal Centro", "endereco": endereco}), "escola centro")
esc_sem = exigir(chamar("POST", f"{EDITAIS}/escolas",
                        {"prefeituraId": pref["id"], "nome": "Escola Rural Boa Vista", "endereco": endereco}), "escola rural")

# Só a Escola Centro tem capacidade logística: a Escola Rural provoca a falha da SAGA (trecho 4).
exigir(chamar("POST", f"{ENTREGAS}/capacidades", {
    "escolaId": esc_com["id"], "capacidadeKg": "2000.00",
    "janela": {"inicio": iso(agora + timedelta(minutes=2)), "fim": iso(prazo + timedelta(days=2))}}), "capacidade")

prod = exigir(chamar("POST", f"{OFERTAS}/produtores",
                     {"nome": "Sítio Boa Vista", "documento": f"5{sufixo}0001"[:11].ljust(11, "0"),
                      "email": "sitio.boavista@example.org"}), "produtor")
produtor = {"X-Authenticated-Role": "produtor", "X-Authenticated-Producer": prod["id"]}
ofertas = {nome: exigir(chamar("POST", f"{OFERTAS}/ofertas", {
    "produtorId": prod["id"], "produto": nome, "quantidadeDisponivel": {"valor": qtd, "unidade": "kg"}}), f"oferta {nome}")
    for nome, qtd in (("Arroz", "800.00"), ("Feijão", "400.00"))}


def edital_com_proposta(titulo, escola, produto, quantidade, preco):
    ed = exigir(chamar("POST", f"{EDITAIS}/editais", {
        "prefeituraId": pref["id"], "titulo": titulo, "prazoEntrega": iso(prazo),
        "criterios": [{"codigo": "ORDEM_ENVIO", "ordem": "ASC", "parametros": {}}],
        "itens": [{"escolaId": escola["id"], "produto": produto, "quantidade": {"valor": quantidade, "unidade": "kg"}}]}), titulo)
    ed = exigir(chamar("POST", f"{EDITAIS}/editais/{ed['id']}/publicacoes", {"versao": ed["versao"]}), f"publicar {titulo}")
    exigir(chamar("POST", f"{COMPRAS}/propostas", {
        "editalId": ed["id"], "itemEditalId": ed["itens"][0]["id"], "ofertaId": ofertas[produto]["id"],
        "quantidade": {"valor": quantidade, "unidade": "kg"}, "precoUnitario": {"valor": preco, "moeda": "BRL"}},
        produtor), f"proposta {titulo}")
    return ed


ed_a = edital_com_proposta("Chamada Pública 01/2027 — Arroz (Escola Centro)", esc_com, "Arroz", "200.00", "6.50")
ed_b = edital_com_proposta("Chamada Pública 02/2027 — Feijão (Escola Rural)", esc_sem, "Feijão", "100.00", "8.00")
ed_c = edital_com_proposta("Chamada Pública 03/2027 — Arroz (já homologada)", esc_com, "Arroz", "150.00", "6.40")

# Edital C já homologado: gera uma compra que a SAGA confirma (trecho 5 mostra o recebimento).
plano = exigir(chamar("POST", f"{COMPRAS}/planos-alocacao", {"editalId": ed_c["id"]}, gestor), "plano C")
exigir(chamar("POST", f"{COMPRAS}/planos-alocacao/{plano['id']}/homologacoes", {"versao": plano["versao"]}, gestor), "homologação C")
estado = "?"
for _ in range(40):
    _, lista = chamar("GET", f"{COMPRAS}/compras?editalId={ed_c['id']}")
    estado = lista.get("items", [{}])[0].get("status", "?") if lista.get("items") else "?"
    if estado in ("CONFIRMADA", "CANCELADA"):
        break
    time.sleep(0.5)

print(f"""
Pronto. Compra do Edital C: {estado}.

Use estes UUIDs na tela de login do front (http://localhost:8080):
  Gestor da prefeitura ............ {pref['id']}
  Escola Municipal Centro ......... {esc_com['id']}   (confirma o recebimento, trecho 5)
  Escola Rural Boa Vista .......... {esc_sem['id']}   (sem capacidade: provoca a falha da SAGA)
  Produtor (Sítio Boa Vista) ...... {prod['id']}

Para o vídeo:
  Trecho 3: Planos > gerar plano do "{ed_a['titulo']}" > Homologar > /demo
  Trecho 4: Planos > gerar plano do "{ed_b['titulo']}" > Homologar > /demo (compensação)
  Trecho 5: Compras (gestor) mostra a compra do Edital C; a escola confirma o recebimento em Entregas
""")
