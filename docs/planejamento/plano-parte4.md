# Plano de trabalho da Parte 4 — Sistema em funcionamento

> Organização interna do grupo. A Parte 4 é apresentada **ao vivo**: fluxo de ponta a ponta, SAGA com falha e compensação provocada na hora, CQRS refletindo uma escrita, bancos separados evidenciados e uma funcionalidade com LLM (RAG + LangChain + resiliência).

## 1. Decisões tomadas

| Tema | Decisão |
|---|---|
| Escopo de API | **Implementar todos os endpoints dos contratos da Parte 2**: 90 operações, das quais 18 já existem; faltam 72, mais os endpoints novos da seção 7 |
| Front | **React + Vite**, uma aplicação com duas áreas (`/prefeitura` e `/produtor`) e um painel `/demo`, servida por um contêiner NGINX atrás do gateway |
| LLM | **Modelo local com Ollama**, em contêiner no compose |
| Roteiro da demonstração | A definir pelo grupo |

### 1.1 Proposta técnica para o LLM (confirmar no primeiro teste)

| Item | Proposta | Observação |
|---|---|---|
| Serviço | `assistente` (Python + FastAPI + LangChain), mesmo modelo base dos outros serviços | 5º serviço, com banco próprio |
| Modelo de geração | `qwen2.5:3b` ou `llama3.2:3b` no Ollama | Modelos pequenos (~2 GB), rodam em CPU; testar qualidade em português |
| Embeddings | `bge-m3` (multilíngue) ou `nomic-embed-text` no Ollama | Testar recuperação em português |
| Base vetorial | **pgvector** em `pg-assistente` | Mantém database per service e o padrão PostgreSQL |
| Base de conhecimento | Documentos públicos do PNAE: Lei 11.947/2009, resolução do FNDE e Caderno de Compras da Agricultura Familiar | Já usados como referência na Parte 1 |
| Propósito | Ajudar o produtor a participar das chamadas públicas: dúvidas sobre o processo (RAG) e editais abertos compatíveis com a produção dele (tool) | Acessado pelo app do produtor, via BFF produtor |
| Custo | Local: sem custo por token; a análise compara tempo de resposta e consumo de máquina com o custo estimado de uma API paga em escala | Exigido no enunciado |

**Risco principal:** desempenho do Ollama em CPU no Docker Desktop. Testar logo no início, em cada máquina, quanto tempo uma resposta leva. Se for lento demais, usar o modelo menor ou rodar o Ollama direto no Windows (fora do contêiner).

## 2. Critérios da divisão

1. **Cada pessoa continua dona do que já construiu** nas Partes 2 e 3, mantendo coerência no histórico de commits.
2. **Quem implementa uma lógica complexa também expõe os endpoints dela no BFF**: quem faz a SAGA é quem publica a API da SAGA.
3. **Carga parecida para os três**: endpoints de BFF são em geral repasses ao serviço dono e pesam menos que um endpoint com regra de negócio; SAGA, LLM e front são os blocos grandes.

| Pessoa | Frente | Bloco grande | Endpoints de serviço | Endpoints de BFF |
|---|---|---|---:|---:|
| **José** | SAGA e fluxo de escrita da compra | SAGA + outbox/relay/inbox | 8 + 1 novo | 9 + 1 novo |
| **Camily** | Dados, consultas, CQRS e IA | CQRS + assistente (LLM) | 15 + 2 novos (assistente) | — |
| **Daniel** | Front e borda | Front completo | — | 40 + 2 novos |

## 3. Tarefas por pessoa

### José — SAGA e fluxo de escrita da compra

*Já construiu Compras, Entregas, o RabbitMQ e o compose.*

- [ ] **J-01:** outbox + relay nos serviços (tabela `outbox`, publicação com *publisher confirm*, backoff). → [`02-dados-outbox.md`](../parte2/02-dados-outbox.md) §7
- [ ] **J-02:** inbox + consumidor com idempotência por `messageId`, retry e DLQ. → [`02-dados-outbox.md`](../parte2/02-dados-outbox.md) §8–§9
- [ ] **J-03:** planos de alocação em Compras: `POST /planos-alocacao`, `GET /planos-alocacao`, `GET /planos-alocacao/{id}`, `PATCH /planos-alocacao/{id}`. → [`compras.openapi.json`](../parte2/openapi/compras.openapi.json)
- [ ] **J-04:** homologação `POST /planos-alocacao/{id}/homologacoes` (`202`), que cria as compras e inicia as SAGAs. → [`05-saga.md`](../parte2/05-saga.md) §3
- [ ] **J-05:** orquestrador: `saga_compra`, `saga_operacao`, avanço passo a passo e compensações em ordem inversa. → [`05-saga.md`](../parte2/05-saga.md) §4–§6
- [ ] **J-06:** participantes: `AlocarDemanda`/`LiberarDemanda` (Editais), `ReservarOferta`/`LiberarOferta` (Ofertas), `AgendarEntrega`/`CancelarAgendamento` (Entregas), com `UPDATE` condicional; cria as tabelas `alocacao_demanda`, `reserva_oferta`, `agendamento` e `entrega`. → [`06-mensagens.md`](../parte2/06-mensagens.md) §3
- [ ] **J-07:** eventos para a projeção: `CompraCriada`, `SagaProgrediu`, `CompraConfirmada`, `CompraCancelada`. → [`03-cqrs.md`](../parte2/03-cqrs.md) §4
- [ ] **J-08:** cenário de falha reproduzível: escola sem capacidade logística na janela → `AgendamentoRejeitado` → `LiberarOferta` → `LiberarDemanda` → Compra `CANCELADA`. → [`05-saga.md`](../parte2/05-saga.md) §8
- [ ] **J-09:** `POST /propostas/{id}/retiradas`, `GET /compras/{id}/saga` (novo, seção 7.1).
- [ ] **J-10:** recebimento e pagamento: `POST /entregas/{id}/recebimentos` em Entregas (publica `EntregaRecebida`) e `GET /compras/{id}/liberacao-pagamento` em Compras. → [`05-saga.md`](../parte2/05-saga.md) §10
- [ ] **J-11:** os mesmos endpoints nos BFFs (seção 6.2).

**Aceite:** pelo front, uma homologação confirma a compra e outra, para a escola sem capacidade, termina `CANCELADA` com saldo e produção devolvidos; o efeito e a compensação aparecem no banco de cada serviço; o recebimento libera o pagamento.

### Camily — Dados, consultas, CQRS e IA

*Já construiu o modelo base dos serviços, Editais, Ofertas e os bancos.*

- [ ] **C-01:** Editais: `GET /escolas`, `PATCH /editais/{id}`, `POST /editais/{id}/publicacoes`, `POST /editais/{id}/encerramentos`. → [`editais.openapi.json`](../parte2/openapi/editais.openapi.json)
- [ ] **C-02:** Ofertas: `PATCH /produtores/{id}`, `PATCH /ofertas/{id}`, `GET /reservas/{id}` (este depois da tabela `reserva_oferta` de J-06). → [`ofertas.openapi.json`](../parte2/openapi/ofertas.openapi.json)
- [ ] **C-03:** Compras, leitura: `GET /propostas`, `GET /compras`, `GET /compras/{id}`. → [`compras.openapi.json`](../parte2/openapi/compras.openapi.json)
- [ ] **C-04:** Entregas, consultas: `GET /capacidades`, `PATCH /capacidades/{id}`, `GET /entregas`, `GET /entregas/{id}`. → [`entregas.openapi.json`](../parte2/openapi/entregas.openapi.json)
- [ ] **C-05:** CQRS: projetor que consome os eventos de Compras e grava `acompanhamento_compra`; `GET /compras/{id}/acompanhamento` lendo só a projeção. → [`03-cqrs.md`](../parte2/03-cqrs.md)
- [ ] **C-06:** infraestrutura do LLM no compose: `ollama` (com volume para os modelos), `pg-assistente` com pgvector e o serviço `assistente` (seção 7.3).
- [ ] **C-07:** RAG: ingestão dos documentos, divisão em trechos, embeddings, gravação no pgvector, recuperação e geração com chain do LangChain.
- [ ] **C-08:** tool do LangChain que consulta os editais abertos em Editais (dados reais do sistema).
- [ ] **C-09:** resiliência (pelo menos 2 exigidas): timeout + retry com backoff, cache das respostas, fallback quando o modelo cai e circuit breaker.
- [ ] **C-10:** API do assistente: `POST /perguntas` e `GET /metricas` (seção 7.2).
- [ ] **C-11:** avaliação do RAG com 5 ou mais perguntas de teste, comparando a resposta com e sem recuperação.
- [ ] **C-12:** análise de latência (tempo medido) e de custo por operação em escala; ADR da escolha do modelo local.

**Aceite:** uma escrita em Compras aparece no acompanhamento em poucos segundos; o assistente responde uma dúvida do PNAE citando o documento e lista editais reais; com o Ollama parado, o assistente responde pelo fallback em vez de travar.

### Daniel — Front e borda

*Já construiu o gateway, o `authn-verify` e os BFFs.*

- [ ] **D-01:** cliente HTTP comum em cada BFF (repasse ao serviço, paginação, links HATEOAS, `Location`, propagação de `X-Correlation-Id` e `Idempotency-Key`).
- [ ] **D-02:** endpoints do BFF prefeitura da seção 6.2 (prefeituras, escolas, editais, propostas, compras, acompanhamento, capacidades e entregas).
- [ ] **D-03:** endpoints do BFF produtor da seção 6.2 (editais, produtores, ofertas, reservas, propostas, compras, acompanhamento e entregas).
- [ ] **D-04:** rotas do assistente: `POST /produtor/api/v1/assistente/perguntas` e `GET /prefeitura/api/v1/assistente/metricas`.
- [ ] **D-05:** projeto React + Vite, Dockerfile multi-stage (Node faz o build, NGINX serve), contêiner `frontend` no compose e rota `/` no gateway (mesma origem, sem CORS).
- [ ] **D-06:** área `/prefeitura` (portal, tela larga): editais, propostas, plano de alocação, homologação, acompanhamento das compras, capacidades e recebimento.
- [ ] **D-07:** área `/produtor` (layout de celular): editais, ofertas, propostas, compras e a tela do assistente.
- [ ] **D-08:** painel `/demo` para a apresentação: linha do tempo da SAGA por compra, compras confirmadas e canceladas, acompanhamento (CQRS) atualizando e indicadores do assistente.
- [ ] **D-09:** script de dados de demonstração (prefeitura, escolas, editais, produtores, ofertas e uma escola sem capacidade para a falha).
- [ ] **D-10:** README: como subir tudo do zero, incluindo o download dos modelos do Ollama.

**Aceite:** a demonstração inteira é feita pelo navegador em `http://localhost:8080`, sem precisar do terminal, exceto para evidenciar os bancos separados.

## 4. Ordem das dependências

| Fase | José | Camily | Daniel |
|---|---|---|---|
| **1. Fundações** (ninguém depende de ninguém) | Outbox/relay e inbox (J-01, J-02) | Endpoints de Editais, Ofertas e Entregas (C-01, C-02, C-04) e infraestrutura do Ollama (C-06) | Cliente comum dos BFFs (D-01) e estrutura do front (D-05) |
| **2. Fluxo principal** | Planos, homologação, orquestrador e participantes (J-03 a J-06) | Consultas de Compras (C-03) e RAG com tool (C-07, C-08) | Endpoints dos BFFs e telas, com dados de exemplo onde o serviço ainda não existe (D-02, D-03, D-06, D-07) |
| **3. Partes que dependem das outras** | Eventos, falha, retirada e `/saga` (J-07 a J-09) | CQRS (C-05), `GET /reservas/{id}`, resiliência e API do assistente (C-09, C-10) | Painel `/demo` e rotas do assistente (D-04, D-08) |
| **4. Fechamento** | Recebimento e pagamento (J-10, J-11) | Avaliação, latência e custo (C-11, C-12) | Dados de demonstração e README (D-09, D-10) |

Ao final: ensaio da história completa pelo navegador, incluindo a falha, e todos os PRs na `main` antes do congelamento do repositório (23h59 da véspera da apresentação).

## 5. Contratos

| Contrato | Entre | Situação |
|---|---|---|
| Endpoints de serviços e BFFs | Todos | **Já definidos** nos OpenAPI da Parte 2 ([`openapi/`](../parte2/openapi/README.md)); donos na seção 6 |
| Eventos da projeção CQRS | José → Camily | **Já definidos** em [`06-mensagens.md`](../parte2/06-mensagens.md) §5 (`CompraCriada`, `SagaProgrediu`, `CompraConfirmada`, `CompraCancelada`) |
| Linha do tempo da SAGA para o painel | José ↔ Daniel | **Proposta** na seção 7.1 |
| API do assistente | Camily ↔ Daniel | **Proposta** na seção 7.2 |
| Nomes novos no compose e no `.env` | Todos | **Proposta** na seção 7.3 |
| Dados de demonstração | Todos | Definir junto com o roteiro |

## 6. Inventário de endpoints e donos

Situação em 29/11: **18 de 90** operações dos contratos implementadas.

### 6.1 Serviços de domínio (23 faltando)

| Serviço | Endpoint | Dono | Depende de |
|---|---|---|---|
| Editais | `GET /escolas` | Camily | — |
| Editais | `PATCH /editais/{id}` | Camily | — |
| Editais | `POST /editais/{id}/publicacoes` | Camily | — |
| Editais | `POST /editais/{id}/encerramentos` | Camily | — |
| Ofertas | `PATCH /produtores/{id}` | Camily | — |
| Ofertas | `PATCH /ofertas/{id}` | Camily | — |
| Ofertas | `GET /reservas/{id}` | Camily | Tabela `reserva_oferta` (J-06) |
| Compras | `GET /propostas` | Camily | — |
| Compras | `GET /compras` | Camily | Compras criadas na homologação (J-04) |
| Compras | `GET /compras/{id}` | Camily | J-04 |
| Compras | `GET /compras/{id}/acompanhamento` | Camily | Projeção CQRS (C-05) |
| Entregas | `GET /capacidades` | Camily | — |
| Entregas | `PATCH /capacidades/{id}` | Camily | — |
| Entregas | `GET /entregas` | Camily | Entregas criadas no agendamento (J-06) |
| Entregas | `GET /entregas/{id}` | Camily | J-06 |
| Compras | `POST /propostas/{id}/retiradas` | José | — |
| Compras | `POST /planos-alocacao` | José | — |
| Compras | `GET /planos-alocacao` | José | — |
| Compras | `GET /planos-alocacao/{id}` | José | — |
| Compras | `PATCH /planos-alocacao/{id}` | José | — |
| Compras | `POST /planos-alocacao/{id}/homologacoes` | José | Inicia a SAGA |
| Compras | `GET /compras/{id}/liberacao-pagamento` | José | Recebimento da entrega |
| Entregas | `POST /entregas/{id}/recebimentos` | José | Publica `EntregaRecebida` → pagamento |

### 6.2 BFFs (49 faltando)

| BFF | Endpoints | Dono |
|---|---|---|
| Prefeitura | `POST /planos-alocacao`, `GET /planos-alocacao`, `GET /planos-alocacao/{id}`, `PATCH /planos-alocacao/{id}`, `POST /planos-alocacao/{id}/homologacoes`, `GET /compras/{id}/liberacao-pagamento`, `POST /entregas/{id}/recebimentos` | José |
| Produtor | `POST /propostas/{id}/retiradas`, `GET /compras/{id}/liberacao-pagamento` | José |
| Prefeitura | `POST /prefeituras`, `GET /prefeituras/{id}`, `POST /escolas`, `GET /escolas`, `GET /escolas/{id}`, `POST /editais`, `GET /editais`, `GET /editais/{id}`, `PATCH /editais/{id}`, `POST /editais/{id}/publicacoes`, `POST /editais/{id}/encerramentos`, `GET /propostas`, `GET /propostas/{id}`, `GET /compras`, `GET /compras/{id}`, `GET /compras/{id}/acompanhamento`, `POST /capacidades`, `GET /capacidades`, `GET /capacidades/{id}`, `PATCH /capacidades/{id}`, `GET /entregas`, `GET /entregas/{id}` | Daniel |
| Produtor | `GET /editais`, `GET /editais/{id}`, `POST /produtores`, `GET /produtores/{id}`, `PATCH /produtores/{id}`, `POST /ofertas`, `GET /ofertas`, `GET /ofertas/{id}`, `PATCH /ofertas/{id}`, `GET /reservas/{id}`, `POST /propostas`, `GET /propostas`, `GET /propostas/{id}`, `GET /compras`, `GET /compras/{id}`, `GET /compras/{id}/acompanhamento`, `GET /entregas`, `GET /entregas/{id}` | Daniel |

Total: José 9, Daniel 40. A maior parte repassa a chamada ao serviço dono, adaptando paginação, links HATEOAS e `Location`; o cliente comum (D-01) reduz cada um a poucas linhas.

### 6.3 Endpoints novos (fora dos contratos da Parte 2)

| Componente | Endpoint | Dono | Para quê |
|---|---|---|---|
| Compras | `GET /compras/{id}/saga` | José | Linha do tempo da SAGA (seção 7.1) |
| BFF prefeitura | `GET /compras/{id}/saga` | José | Repassa para o painel `/demo` |
| Assistente | `POST /perguntas` | Camily | Pergunta ao assistente (seção 7.2) |
| Assistente | `GET /metricas` | Camily | Indicadores para o painel |
| BFF produtor | `POST /assistente/perguntas` | Daniel | Repassa ao assistente |
| BFF prefeitura | `GET /assistente/metricas` | Daniel | Indicadores no painel `/demo` |

Cada endpoint novo entra no OpenAPI do componente no mesmo PR em que é implementado.

## 7. Propostas para os contratos que faltavam

### 7.1 Linha do tempo da SAGA

O acompanhamento (CQRS) só traz a etapa atual (`etapaSaga`). Para o painel mostrar cada passo, Compras expõe o histórico gravado em `saga_operacao`:

`GET /api/v1/compras/{id}/saga` → `200`

```json
{
  "compraId": "8f14e45f-ceea-4e7a-a1b2-c3d4e5f60718",
  "sagaId": "b7c6d5e4-3333-4f2a-8c1d-0e9f8a7b6c55",
  "estado": "CANCELADA",
  "motivoFalha": "AgendamentoRejeitado: capacidade insuficiente na janela",
  "passos": [
    {"ordem": 1, "comando": "AlocarDemanda", "servico": "editais", "tipo": "EXECUCAO", "estado": "CONCLUIDO", "atualizadoEm": "2026-12-10T10:00:01-03:00"},
    {"ordem": 2, "comando": "ReservarOferta", "servico": "ofertas", "tipo": "EXECUCAO", "estado": "CONCLUIDO", "atualizadoEm": "2026-12-10T10:00:02-03:00"},
    {"ordem": 3, "comando": "AgendarEntrega", "servico": "entregas", "tipo": "EXECUCAO", "estado": "REJEITADO", "atualizadoEm": "2026-12-10T10:00:03-03:00"},
    {"ordem": 4, "comando": "LiberarOferta", "servico": "ofertas", "tipo": "COMPENSACAO", "estado": "CONCLUIDO", "atualizadoEm": "2026-12-10T10:00:04-03:00"},
    {"ordem": 5, "comando": "LiberarDemanda", "servico": "editais", "tipo": "COMPENSACAO", "estado": "CONCLUIDO", "atualizadoEm": "2026-12-10T10:00:05-03:00"}
  ]
}
```

É uma leitura operacional do modelo de escrita, usada só pelo painel; a tela de acompanhamento continua lendo a projeção.

### 7.2 API do assistente

`POST /api/v1/perguntas`

```json
{ "pergunta": "Quais documentos preciso para participar de uma chamada pública?", "produtorId": "9e8d7c6b-6666-4a5b-8c7d-6e5f4a3b2c88" }
```

`200`

```json
{
  "resposta": "Para participar, o agricultor familiar precisa ...",
  "fontes": [{"documento": "Caderno de Compras da Agricultura Familiar", "trecho": "..."}],
  "ferramentasUsadas": ["editais_abertos"],
  "usouCache": false,
  "usouFallback": false,
  "modelo": "qwen2.5:3b",
  "latenciaMs": 4210
}
```

- `produtorId` é opcional; quando presente, a tool considera os produtos desse produtor.
- Com o modelo indisponível, a resposta continua `200`, com `usouFallback: true` e os trechos recuperados no lugar da geração.
- `GET /api/v1/metricas` devolve: total de perguntas, latência média e p95, acertos de cache e fallbacks.

### 7.3 Nomes novos no compose e no `.env`

| Tipo | Nome | Observação |
|---|---|---|
| Contêiner | `frontend` | NGINX servindo o build do React; rede `borda`; o gateway roteia `/` para ele |
| Contêiner | `assistente` | Serviço FastAPI + LangChain; redes `aplicacao`, `dados-assistente` e `ia` |
| Contêiner | `pg-assistente` | PostgreSQL com pgvector; rede `dados-assistente` |
| Contêiner | `ollama` | Modelos locais; rede `ia` |
| Rede | `dados-assistente` | `internal: true` |
| Rede | `ia` | Ligação entre `assistente` e `ollama`; **não interna**, porque o Ollama baixa os modelos da internet na primeira subida |
| Volume | `pg-assistente-dados`, `ollama-modelos` | Persistência da base vetorial e dos modelos baixados |
| `.env` | `ASSISTENTE_DB_PASSWORD`, `OLLAMA_MODELO`, `OLLAMA_MODELO_EMBEDDINGS` | Atualizar o `.env.example` no mesmo PR |

## 8. Regras

1. Uma branch por tarefa ou grupo de tarefas, PR revisado por outra pessoa e commits pequenos e frequentes (a distribuição no tempo conta na nota individual).
2. Cada pessoa faz os commits do próprio trabalho, no próprio computador e com o próprio `user.email`.
3. Ninguém fica bloqueado: enquanto uma dependência não fica pronta, usar dados de exemplo e trocar depois, como na Parte 3.
4. `docker compose up -d --build` precisa continuar subindo tudo a partir da `main` depois de cada merge.
5. Senhas e configurações só no `.env`; o `.env.example` é atualizado junto com cada variável nova.
6. Na apresentação, os três falam sobre a própria frente e precisam conseguir responder sobre as dos outros (a arguição é nominal).
