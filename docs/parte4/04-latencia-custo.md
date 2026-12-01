# Assistente: latência e custo

Medições na mesma máquina de [`01-assistente-infraestrutura.md`](./01-assistente-infraestrutura.md) (RTX 3050 4 GB, Ryzen 5, Ollama com `qwen2.5:3b` e `bge-m3`). Script de latência: [`servicos/assistente/app/desempenho.py`](../../servicos/assistente/app/desempenho.py) (`docker compose exec assistente python -m app.desempenho 3`).

## 1. Latência

**Por etapa, sem cache** (36 perguntas: 24 pelo RAG e 12 pela tool):

| Etapa | Média | p95 |
|---|---:|---:|
| Decisão de rota (modelo, JSON curto) | 768 ms | 847 ms |
| Embedding da pergunta + busca no pgvector | 123 ms | 141 ms |
| Tool: consulta aos serviços Editais e Ofertas | 51 ms | 69 ms |
| Geração da resposta (RAG) | 5.925 ms | 8.466 ms |
| Geração da resposta (tool) | 4.701 ms | 7.673 ms |
| **Total de uma pergunta pelo RAG** | **6,8 s** | **9,4 s** |
| **Total de uma pergunta pela tool** | **5,6 s** | **8,5 s** |

**Pelos mecanismos de resiliência** (medidos nos testes do assistente):

| Situação | Tempo |
|---|---:|
| Resposta vinda do cache | 2 a 4 ms |
| Fallback com o Ollama fora do ar (circuito aberto pelo monitor) | 14 a 70 ms |
| Primeira pergunta depois da subida, sem aquecimento | ~18 s (resolvido aquecendo os modelos na subida) |

**Conclusão:** quase todo o tempo é a **geração** do texto; recuperação e tool somam menos de 0,2 s. O cache torna instantâneas as perguntas repetidas, e o fallback garante resposta mesmo sem o modelo.

## 2. Custo por operação

Tokens medidos por resposta: **1.312 de entrada** (pergunta + trechos ou dados da tool) e **129 de saída**, em média.

| | Modelo local (este projeto) | API paga de referência (gpt-4o-mini) |
|---|---|---|
| Como se calcula | Energia da placa de vídeo: **64 W medidos** durante a bateria × 6,8 s por pergunta ≈ 0,00012 kWh | 1.312 × US$ 0,15/1M + 129 × US$ 0,60/1M |
| Por pergunta | ≈ **R$ 0,00012** (tarifa de ~R$ 1,00/kWh) | ≈ **US$ 0,00027** |
| 100 mil perguntas por mês | ≈ **R$ 12** de energia | ≈ **US$ 27** |

Premissas: tarifa residencial média projetada pela ANEEL para 2026 (~R$ 1,00/kWh, sem tributos); preço de tabela da API citado por agregadores de preço (US$ 0,15 e US$ 0,60 por milhão de tokens de entrada e saída). O custo local não inclui a compra do computador nem o resto do consumo do notebook.

**Conclusão:** nos dois casos o custo por pergunta é muito baixo. O modelo local foi escolhido por **não depender de serviço externo nem enviar dados para fora** e por **não ter custo por uso**. A contrapartida é a latência maior e a capacidade limitada a uma placa: respondendo uma pergunta por vez, cerca de 9 por minuto (~13 mil por dia), o que basta para a demonstração. Em escala maior, seria preciso mais placas ou trocar para uma API, mantendo a mesma interface do LangChain.
