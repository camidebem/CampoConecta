# Assistente: RAG, tool e resiliência

O assistente ajuda o produtor a **entender as regras do PNAE** (RAG sobre documentos oficiais) e a **encontrar editais abertos** (tool que consulta dados reais do sistema).

## 1. Base de conhecimento

Três documentos públicos, extraídos para texto em [`servicos/assistente/conhecimento/`](../../servicos/assistente/conhecimento) pelo script [`scripts/extrair-conhecimento.py`](../../scripts/extrair-conhecimento.py):

| Documento | Prioridade |
|---|---|
| Lei 11.947/2009, texto compilado sem as redações revogadas (inclui a Lei 15.226/2025: mínimo de 45% da agricultura familiar desde 01/01/2026) | 1 (lei) |
| Resolução CD/FNDE nº 6/2020 | 2 (norma) |
| Caderno de Compras da Agricultura Familiar (FNDE) | 3 (guia) |

A Resolução e o Caderno são anteriores à Lei 15.226/2025 e levam uma observação de vigência; o prompt manda seguir a fonte de maior prioridade quando elas divergem.

## 2. Pipeline

| Etapa | Como | Código |
|---|---|---|
| Ingestão | Na subida, em segundo plano; só reprocessa documentos alterados (hash) | `app/ingestao.py` |
| Divisão em trechos | `RecursiveCharacterTextSplitter` do LangChain, 1000 caracteres com 150 de sobreposição (434 trechos) | `app/ingestao.py` |
| Embeddings | `bge-m3` no Ollama, 1024 dimensões, implementando a interface `Embeddings` do LangChain | `app/embeddings.py` |
| Base vetorial | pgvector, índice HNSW por cosseno | `app/base_vetorial.py` |
| Recuperação | `BaseRetriever` do LangChain, 4 trechos mais parecidos | `app/base_vetorial.py` |
| Geração | Chains LCEL: prompt → `ChatOllama` (`qwen2.5:3b`) | `app/rag.py` |

## 3. Tool e decisão de rota

Uma chain curta pede ao modelo um JSON `{"ferramenta": true|false, "produto": ...}`. Se `true`, a **tool `editais_abertos`** (um `StructuredTool` do LangChain) consulta os editais publicados no serviço Editais e, com o `produtorId`, os alimentos que o produtor oferta no serviço Ofertas; o modelo então redige a resposta com esses dados. Se `false`, a pergunta segue pelo RAG.

Não foi usado um agente: há uma única tool e uma única decisão (usar ou não), que uma chain de classificação resolve com menos chamadas ao modelo. Em teste, a decisão em JSON acertou 10 de 12 perguntas em ~0,4 s, contra 7 de 10 e até 5 s pedindo ao modelo para chamar a tool diretamente.

## 4. LLM como dependência falível

| Mecanismo | Implementação (`app/resiliencia.py`, `app/cache.py`) |
|---|---|
| Timeout | Por etapa: decisão 8 s, embedding da pergunta 10 s, geração 30 s |
| Retry com backoff | 2 tentativas, backoff exponencial com jitter, só em falhas transitórias (rede, timeout, 5xx) |
| Circuit breaker | Abre após 3 falhas seguidas, por 30 s; um monitor verifica o Ollama a cada 5 s, abre o circuito assim que ele cai e aquece os modelos antes de fechar na volta |
| Cache | Por chave (pergunta normalizada + modo + produtor) no PostgreSQL: 24 h para o RAG, 60 s para a tool; limpo quando a base muda |
| Fallback | Sem o modelo: a decisão de rota usa palavras-chave; o RAG devolve os trechos mais relacionados (busca por texto se nem os embeddings responderem); a tool lista os editais direto dos dados |

## 5. API

`POST /api/v1/perguntas` (pelo BFF produtor: `POST /produtor/api/v1/assistente/perguntas`)

```json
{ "pergunta": "Tem edital aberto para arroz?", "produtorId": "9e8d7c6b-6666-4a5b-8c7d-6e5f4a3b2c88" }
```

`200`, inclusive no fallback:

```json
{
  "resposta": "Edital \"Chamada Pública 01/2027\" está aberto...",
  "rota": "ferramenta",
  "fontes": [],
  "editais": [{"editalId": "...", "titulo": "...", "prazoEntrega": "...", "itens": [{"produto": "Arroz", "saldo": {"valor": "300.00", "unidade": "kg"}, "escola": "Escola Municipal Centro"}]}],
  "ferramentasUsadas": ["editais_abertos"],
  "usouRecuperacao": true,
  "usouCache": false,
  "usouFallback": false,
  "motivoFallback": null,
  "modelo": "qwen2.5:3b",
  "tokens": {"entrada": 640, "saida": 52},
  "latenciaMs": 2045
}
```

- Na rota `rag`, `fontes` traz `indice`, `documento`, `fonte` (URL), `similaridade` e `trecho`; `editais` vem vazio.
- `usarRecuperacao: false` responde só com o modelo (usado na avaliação, sem fallback).
- `GET /api/v1/metricas`: perguntas por rota, acertos do cache, fallbacks, latência (média, p50, p95), tokens médios, estado do circuito e tamanho da base.

Avaliação do RAG: [`03-avaliacao-rag.md`](./03-avaliacao-rag.md). Latência e custo: [`04-latencia-custo.md`](./04-latencia-custo.md).
