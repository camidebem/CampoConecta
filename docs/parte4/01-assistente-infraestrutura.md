# Assistente: infraestrutura do LLM local

O assistente do produtor usa um **modelo de linguagem local**, servido pelo **Ollama**, e uma **base vetorial no PostgreSQL com pgvector**. Este documento registra como a infraestrutura foi montada e as medições de tempo de resposta que orientaram as decisões.

## 1. Componentes

| Contêiner | Imagem | Papel | Redes |
|---|---|---|---|
| `ollama` | [`infra/ollama`](../../infra/ollama/Dockerfile), sobre `ollama/ollama:0.6.8` | Servidor dos modelos de geração e de embeddings | `ia` |
| `pg-assistente` | [`infra/postgres`](../../infra/postgres/Dockerfile) com base `pgvector/pgvector:0.8.0-pg16` | Banco do assistente: base vetorial, cache e métricas | `dados-assistente` (interna) |
| `assistente` | [`servicos/assistente`](../../servicos/assistente/Dockerfile), mesmo modelo multi-stage dos serviços | API do assistente (RAG, tool, resiliência) | `aplicacao`, `dados-assistente`, `ia` |

| Modelo | Uso | Tamanho |
|---|---|---|
| `qwen2.5:3b` | Geração das respostas | ~1,9 GB em disco, ~3,1 GB em memória |
| `bge-m3` | Embeddings (multilíngue, bom em português), vetores de 1024 dimensões | ~1,2 GB em disco, ~0,7 GB em memória |

Os nomes dos modelos ficam no `.env` (`OLLAMA_MODELO` e `OLLAMA_MODELO_EMBEDDINGS`).

## 2. Decisões

| Decisão | Por quê |
|---|---|
| **Imagem do Ollama customizada**, que baixa os modelos sozinha na primeira subida | O sistema continua subindo com um único comando; depois os modelos ficam no volume `ollama-modelos` e não são baixados de novo |
| **Rede `ia` não interna** | O Ollama precisa de internet para baixar os modelos. Os bancos continuam em redes internas |
| **O assistente não depende da saúde do Ollama** (`depends_on: service_started`) | O LLM é uma dependência remota falível: sem ele, o assistente sobe e responde pelo fallback. O `/health` do assistente depende só do banco e apenas **informa** a situação do modelo |
| **Mesma receita do Postgres, com outra base** (`IMAGEM_BASE`) e extensões pedidas por `EXTENSOES` | O `pg-assistente` reaproveita o usuário da aplicação sem superusuário. A extensão `vector` é criada pelo admin na criação do banco, porque exige superusuário |
| **GPU opcional**, num arquivo separado ([`docker-compose.gpu.yml`](../../docker-compose.gpu.yml)) | Com a reserva de GPU no compose principal, o contêiner não subiria em máquinas sem placa NVIDIA |
| **Embeddings no processador e geração na placa de vídeo** | Ver a seção 3: com os dois modelos na placa, cada pergunta levava 17 s |

## 3. Medições de tempo de resposta

Medido em 30/11/2026 numa máquina com Ryzen 5 7535HS (6 núcleos), 23 GB de RAM e RTX 3050 Laptop com 4 GB de memória de vídeo. Docker Desktop com WSL 2, Ollama 0.6.8.

### 3.1 Geração isolada (`qwen2.5:3b`, respostas curtas de até 120 tokens)

| Situação | Tempo |
|---|---|
| Primeira chamada (inclui carregar o modelo) | 4,4 s, sendo 3,3 s só para carregar |
| Com o modelo carregado, média de 5 perguntas | **1,06 s** (mínimo 0,42 s, máximo 1,60 s) |
| Velocidade de geração na placa de vídeo | **50 tokens/s** |
| Embedding de 1 trecho (`bge-m3`) | 118 ms |
| Embedding de 10 trechos de uma vez | 509 ms |

### 3.2 Ciclo real de uma pergunta do RAG (embedding da pergunta + geração)

| Configuração | Média por pergunta | Observação |
|---|---|---|
| Os dois modelos na placa de vídeo | **17,3 s** | Os dois não cabem juntos em 4 GB: o Ollama troca um pelo outro a cada pergunta, gastando ~16 s só carregando modelos |
| **Embeddings no processador, geração na placa** | **0,99 s** | Os dois ficam carregados ao mesmo tempo; o embedding no processador leva ~100 ms |
| Tudo no processador (máquina sem placa NVIDIA) | **3,12 s** | Aceitável para a demonstração |

**Decisão:** as chamadas de embedding usam a opção `num_gpu: 0` do Ollama, que roda o modelo de embeddings no processador. Assim a placa fica só com o modelo de geração. Em máquinas sem placa, nada muda.

### 3.3 Observação para a avaliação do RAG

Sem recuperação, o modelo respondeu que PNAE significa "Programa Nacional de **Aquisição de Alimentos**" (o correto é "Programa Nacional de **Alimentação Escolar**"). Esse tipo de erro é o que a avaliação com e sem recuperação (C-11) deve mostrar.

## 4. Como subir

```sh
docker compose up -d --build                                    # só processador
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build   # com placa NVIDIA
```

Na primeira subida, o Ollama baixa cerca de 3 GB de modelos (cerca de 70 s numa conexão de 40 MB/s). Para acompanhar:

```sh
docker compose logs -f ollama          # termina com "Modelos prontos."
```

Durante o download, o `/health` do assistente responde `"llm": {"status": "baixando_modelos"}`; depois, `"status": "ok"`.
