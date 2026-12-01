# ADR 0008 — LLM local com Ollama no assistente do produtor

- **Status:** aceito
- **Data:** 2026-12-01
- **Relacionados:** [`docs/parte4/01-assistente-infraestrutura.md`](../parte4/01-assistente-infraestrutura.md), [`04-latencia-custo.md`](../parte4/04-latencia-custo.md)

## Contexto

A Parte 4 exige um LLM com propósito real no domínio, RAG, LangChain e tratamento do LLM como dependência remota falível. O assistente ajuda o produtor a entender as regras do PNAE e a encontrar editais abertos.

## Decisão

Usar modelos **locais**, servidos pelo **Ollama** em contêiner: `qwen2.5:3b` para geração e `bge-m3` para embeddings, com a base vetorial no **pgvector**. A placa de vídeo é opcional (`docker-compose.gpu.yml`).

## Alternativas consideradas

| Alternativa | Motivo da rejeição |
|---|---|
| API paga (ex.: gpt-4o-mini) | Custo por uso, chave secreta para cada integrante e dependência de internet na demonstração |
| Modelo maior (7B ou mais) | Não cabe na placa de 4 GB junto com o modelo de embeddings |
| Base vetorial dedicada (ex.: Chroma) | Mais um tipo de banco para operar; o pgvector mantém o padrão PostgreSQL do projeto |

## Consequências

**Positivas:** sem custo por uso, sem dados saindo da máquina, demonstração funciona sem internet depois do primeiro download.

**Negativas:** respostas mais lentas (~6 s) e qualidade limitada do modelo pequeno, compensadas pelo RAG, pelo cache e pelo fallback; primeira subida baixa ~3 GB de modelos.
