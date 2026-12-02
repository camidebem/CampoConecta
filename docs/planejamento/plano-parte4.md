# Plano de trabalho da Parte 4 — Sistema em funcionamento

> Organização interna do grupo. A Parte 4 é apresentada **ao vivo**: fluxo de ponta a ponta, SAGA com falha e compensação provocada na hora, CQRS refletindo uma escrita, bancos separados evidenciados e uma funcionalidade com LLM (RAG + LangChain + resiliência).

## 1. Decisões tomadas

| Tema | Decisão |
|---|---|
| Escopo de API | **Implementar todos os endpoints dos contratos da Parte 2**: 90 operações, das quais 18 já existem; faltam 72, mais os endpoints novos da seção 7 |
| Front | **React + Vite**, uma aplicação com duas áreas (`/prefeitura` e `/produtor`) e um painel `/demo`, servida por um contêiner NGINX atrás do gateway |
| LLM | **Modelo local com Ollama**, em contêiner no compose |
| Formato da apresentação | **Vídeo gravado, sem áudio**, com o grupo narrando ao vivo por cima (confirmado com o professor); divisão na seção 9 |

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

- [x] **J-01:** outbox + relay nos serviços (tabela `outbox`, publicação com *publisher confirm*, backoff). → [`02-dados-outbox.md`](../parte2/02-dados-outbox.md) §7 e [`05-outbox-inbox-mensageria.md`](../parte4/05-outbox-inbox-mensageria.md)
- [x] **J-02:** inbox + consumidor com idempotência por `messageId`, retry e DLQ. O consumidor deve ser **reutilizável**: recebe um tipo de mensagem e uma função que aplica o efeito na mesma transação da inbox. O projetor do CQRS (C-05) usa esse mesmo consumidor e a mesma tabela `inbox` de Compras. → [`02-dados-outbox.md`](../parte2/02-dados-outbox.md) §8–§9 e [`05-outbox-inbox-mensageria.md`](../parte4/05-outbox-inbox-mensageria.md)
- [x] **J-03:** planos de alocação em Compras: `POST /planos-alocacao`, `GET /planos-alocacao`, `GET /planos-alocacao/{id}`, `PATCH /planos-alocacao/{id}`. → [`compras.openapi.json`](../parte2/openapi/compras.openapi.json)
- [x] **J-04:** homologação `POST /planos-alocacao/{id}/homologacoes` (`202`), que insere as compras na tabela `compra` (criada em C-13) e inicia as SAGAs. A coluna `snapshot` deve seguir o schema `SnapshotProposta` do contrato de Compras: `{"editalTitulo", "escolaId", "escolaNome", "produtorNome", "produto", "snapshotAt"}`, copiado da proposta (é o que `GET /compras` devolve, C-03). → [`05-saga.md`](../parte2/05-saga.md) §3
- [x] **J-05:** orquestrador: `saga_compra`, `saga_operacao`, avanço passo a passo e compensações em ordem inversa. `saga_compra` segue o modelo da Parte 2 ([`02-dados-outbox.md`](../parte2/02-dados-outbox.md) §3.3), com `compra_id` único e `estado` (`EM_ANDAMENTO`, `COMPENSANDO`, `CONCLUIDA`, `CANCELADA`): é de onde `GET /compras` lê o `estadoSaga` (C-03). → [`05-saga.md`](../parte2/05-saga.md) §4–§6
- [x] **J-06:** participantes: `AlocarDemanda`/`LiberarDemanda` (Editais), `ReservarOferta`/`LiberarOferta` (Ofertas), `AgendarEntrega`/`CancelarAgendamento` (Entregas), com `UPDATE` condicional; cria as tabelas `alocacao_demanda` e `agendamento` e **grava** em `reserva_oferta` e `entrega`, que já existem (criadas em C-13). → [`06-mensagens.md`](../parte2/06-mensagens.md) §3
- [x] **J-07:** eventos para a projeção: `CompraCriada`, `SagaProgrediu`, `CompraConfirmada`, `CompraCancelada`. → [`03-cqrs.md`](../parte2/03-cqrs.md) §4
- [x] **J-08:** cenário de falha reproduzível: escola sem capacidade logística na janela → `AgendamentoRejeitado` → `LiberarOferta` → `LiberarDemanda` → Compra `CANCELADA`. → [`05-saga.md`](../parte2/05-saga.md) §8
- [x] **J-09:** `POST /propostas/{id}/retiradas`, `GET /compras/{id}/saga` (novo, seção 7.1).
- [x] **J-10:** recebimento e pagamento: `POST /entregas/{id}/recebimentos` em Entregas (publica `EntregaRecebida`) e `GET /compras/{id}/liberacao-pagamento` em Compras. → [`05-saga.md`](../parte2/05-saga.md) §10
- [x] **J-11:** os mesmos endpoints nos BFFs (seção 6.2).

**Aceite:** pelo front, uma homologação confirma a compra e outra, para a escola sem capacidade, termina `CANCELADA` com saldo e produção devolvidos; o efeito e a compensação aparecem no banco de cada serviço; o recebimento libera o pagamento.

### Camily — Dados, consultas, CQRS e IA

*Já construiu o modelo base dos serviços, Editais, Ofertas e os bancos.*

- [x] **C-01:** Editais: `GET /escolas`, `PATCH /editais/{id}`, `POST /editais/{id}/publicacoes`, `POST /editais/{id}/encerramentos`. → [`editais.openapi.json`](../parte2/openapi/editais.openapi.json)
- [x] **C-02:** Ofertas: `PATCH /produtores/{id}`, `PATCH /ofertas/{id}`, `GET /reservas/{id}` (lê a tabela `reserva_oferta` de C-13). → [`ofertas.openapi.json`](../parte2/openapi/ofertas.openapi.json)
- [x] **C-03:** Compras, leitura: `GET /propostas`, `GET /compras`, `GET /compras/{id}`. As consultas de compra leem `compra` (C-13) e o `estadoSaga` de `saga_compra` (J-05), e montam os links HATEOAS do contrato; `GET /propostas` não depende de ninguém. → [`compras.openapi.json`](../parte2/openapi/compras.openapi.json)
- [x] **C-04:** Entregas, consultas: `GET /capacidades`, `PATCH /capacidades/{id}`, `GET /entregas`, `GET /entregas/{id}`. → [`entregas.openapi.json`](../parte2/openapi/entregas.openapi.json)
- [x] **C-05:** CQRS: projetor que consome os eventos de Compras e grava `acompanhamento_compra`; `GET /compras/{id}/acompanhamento` lendo só a projeção. Usa o consumidor e a `inbox` de J-02 (não cria outra inbox) e a fila da projeção definida em [`06-mensagens.md`](../parte2/06-mensagens.md) §6. → [`03-cqrs.md`](../parte2/03-cqrs.md)
- [x] **C-13:** tabelas compartilhadas com a SAGA, seguindo o modelo de dados da Parte 2 ([`02-dados-outbox.md`](../parte2/02-dados-outbox.md) §3): `reserva_oferta` em Ofertas, `compra` em Compras e `entrega` em Entregas. Camily cria as tabelas e os endpoints de consulta; José só grava nelas na SAGA (J-04 e J-06).
- [x] **C-06:** infraestrutura do LLM no compose: `ollama` (com volume para os modelos), `pg-assistente` com pgvector e o serviço `assistente` (seção 7.3).
- [x] **C-07:** RAG: ingestão dos documentos, divisão em trechos, embeddings, gravação no pgvector, recuperação e geração com chain do LangChain.
- [x] **C-08:** tool do LangChain que consulta os editais abertos em Editais (dados reais do sistema).
- [x] **C-09:** resiliência (pelo menos 2 exigidas): timeout + retry com backoff, cache das respostas, fallback quando o modelo cai e circuit breaker.
- [x] **C-10:** API do assistente: `POST /perguntas` e `GET /metricas` (seção 7.2).
- [x] **C-11:** avaliação do RAG com 5 ou mais perguntas de teste, comparando a resposta com e sem recuperação.
- [x] **C-12:** análise de latência (tempo medido) e de custo por operação em escala; ADR da escolha do modelo local.

**Aceite:** uma escrita em Compras aparece no acompanhamento em poucos segundos; o assistente responde uma dúvida do PNAE citando o documento e lista editais reais; com o Ollama parado, o assistente responde pelo fallback em vez de travar.

### Daniel — Front e borda

*Já construiu o gateway, o `authn-verify` e os BFFs.*

- [ ] **D-01:** cliente HTTP comum em cada BFF (repasse ao serviço, paginação, links HATEOAS, `Location`, propagação de `X-Correlation-Id` e `Idempotency-Key`).
- [ ] **D-02:** endpoints do BFF prefeitura da seção 6.2 (prefeituras, escolas, editais, propostas, compras, acompanhamento, capacidades e entregas).
- [ ] **D-03:** endpoints do BFF produtor da seção 6.2 (editais, produtores, ofertas, reservas, propostas, compras, acompanhamento e entregas).
- [ ] **D-04:** rotas do assistente: `POST /produtor/api/v1/assistente/perguntas` e `GET /prefeitura/api/v1/assistente/metricas`. O BFF produtor preenche `produtorId` com o produtor autenticado (`X-Authenticated-Producer`), e não com o valor enviado pelo cliente; a resposta segue a seção 7.2. O BFF precisa de `ASSISTENTE_URL=http://assistente:8000` no compose (o assistente já está na rede `aplicacao`).
- [ ] **D-11:** regras de acesso nos endpoints de consulta, já que os serviços não validam o papel do usuário (a autenticação fica na borda):
  - `GET /escolas` (prefeitura): repassar `prefeituraId` = instituição do gestor autenticado;
  - `GET /capacidades` (prefeitura): buscar as escolas da prefeitura (`GET /escolas?prefeituraId=...`) e consultar as capacidades com `escolaId` de cada uma;
  - `GET /entregas` (produtor): repassar `produtorId` = produtor autenticado; `GET /reservas/{id}` (produtor): devolver `404` se a reserva for de oferta de outro produtor.
  - `GET /propostas`: no produtor, repassar `produtorId` = produtor autenticado; no gestor, buscar os editais da prefeitura (`GET /editais?prefeituraId=...`) e consultar com `editalId` de cada um.
  - `GET /compras/{id}` e `GET /compras`: o proxy genérico dos BFFs precisa repassar `x-authenticated-role` (incluir em `HEADERS_REPASSADOS` no `proxy.py`): Compras usa o papel para nunca mostrar o link `liberacao-pagamento` à escola, como exige o contrato. Escola: repassar `escolaId`; produtor: `produtorId`.
- [ ] **D-05:** projeto React + Vite, Dockerfile multi-stage (Node faz o build, NGINX serve), contêiner `frontend` no compose e rota `/` no gateway (mesma origem, sem CORS).
- [ ] **D-06:** área `/prefeitura` (portal, tela larga): editais, propostas, plano de alocação, homologação, acompanhamento das compras, capacidades e recebimento.
- [ ] **D-07:** área `/produtor` (layout de celular): editais, ofertas, propostas, compras e a tela do assistente.
- [ ] **D-08:** painel `/demo` para a apresentação: linha do tempo da SAGA por compra, compras confirmadas e canceladas, acompanhamento (CQRS) atualizando e indicadores do assistente.
- [ ] **D-09:** script de dados de demonstração, com tudo o que a seção 9.1 lista, para que cada trecho do vídeo possa ser gravado de forma independente.
- [ ] **D-10:** README: como subir tudo do zero, incluindo o download dos modelos do Ollama.

**Aceite:** a demonstração inteira é feita pelo navegador em `http://localhost:8080`, sem precisar do terminal, exceto para evidenciar os bancos separados.

## 4. Ordem das dependências

| Fase | José | Camily | Daniel |
|---|---|---|---|
| **1. Fundações** (ninguém depende de ninguém) | Outbox/relay e inbox (J-01, J-02) | Endpoints de Editais, Ofertas e Entregas (C-01, C-02, C-04), tabelas compartilhadas com a SAGA (C-13) e infraestrutura do Ollama (C-06) | Cliente comum dos BFFs (D-01) e estrutura do front (D-05) |
| **2. Fluxo principal** | Planos, homologação, orquestrador e participantes (J-03 a J-06) | Consultas de Compras (C-03) e RAG com tool (C-07, C-08) | Endpoints dos BFFs e telas, com dados de exemplo onde o serviço ainda não existe (D-02, D-03, D-06, D-07) |
| **3. Partes que dependem das outras** | Eventos, falha, retirada e `/saga` (J-07 a J-09) | CQRS (C-05), `GET /reservas/{id}`, resiliência e API do assistente (C-09, C-10) | Painel `/demo`, rotas do assistente e regras de acesso das consultas (D-04, D-08, D-11) |
| **4. Fechamento** | Recebimento e pagamento (J-10, J-11) | Avaliação, latência e custo (C-11, C-12) | Dados de demonstração e README (D-09, D-10) |

Ao final: ensaio da história completa pelo navegador, incluindo a falha, e todos os PRs na `main` antes do congelamento do repositório (23h59 da véspera da apresentação).

## 5. Contratos

| Contrato | Entre | Situação |
|---|---|---|
| Endpoints de serviços e BFFs | Todos | **Já definidos** nos OpenAPI da Parte 2 ([`openapi/`](../parte2/openapi/README.md)); donos na seção 6 |
| Eventos da projeção CQRS | José → Camily | **Já definidos** em [`06-mensagens.md`](../parte2/06-mensagens.md) §5 (`CompraCriada`, `SagaProgrediu`, `CompraConfirmada`, `CompraCancelada`), com o envelope de §2 (`aggregateVersion` ordena a projeção) |
| Consumidor e inbox | José → Camily | Consumidor reutilizável e uma única `inbox` por serviço (J-02); o projetor do CQRS só registra a sua função (C-05) |
| Formato da compra gravada | José → Camily | `snapshot` no schema `SnapshotProposta` e `estadoSaga` em `saga_compra` (J-04 e J-05), lidos por `GET /compras` (C-03) |
| Tabelas `reserva_oferta`, `compra` e `entrega` | Camily → José | Criadas por Camily (C-13) seguindo [`02-dados-outbox.md`](../parte2/02-dados-outbox.md) §3; a SAGA grava nelas |
| Linha do tempo da SAGA para o painel | José ↔ Daniel | **Proposta** na seção 7.1 |
| API do assistente | Camily ↔ Daniel | **Implementada**; resumo na seção 7.2 |
| Nomes novos no compose e no `.env` | Todos | **Implementados** (C-06); lista na seção 7.3 |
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
| Ofertas | `GET /reservas/{id}` | Camily | Tabela `reserva_oferta` (C-13); dados aparecem com as reservas da SAGA (J-06) |
| Compras | `GET /propostas` | Camily | — (pronto) |
| Compras | `GET /compras` | Camily | Tabela `compra` (C-13) com `snapshot` no formato de J-04, e `estadoSaga` de `saga_compra` (J-05); dados aparecem com a homologação (pronto) |
| Compras | `GET /compras/{id}` | Camily | Tabela `compra` (C-13) e `saga_compra` (J-05) (pronto) |
| Compras | `GET /compras/{id}/acompanhamento` | Camily | Projeção CQRS (C-05) (pronto) |
| Entregas | `GET /capacidades` | Camily | — |
| Entregas | `PATCH /capacidades/{id}` | Camily | — |
| Entregas | `GET /entregas` | Camily | Tabela `entrega` (C-13); dados aparecem com o agendamento da SAGA (J-06) |
| Entregas | `GET /entregas/{id}` | Camily | Tabela `entrega` (C-13) |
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

### 7.2 API do assistente (implementada)

Contrato completo, com exemplos de resposta: [`docs/parte4/02-assistente-rag.md`](../parte4/02-assistente-rag.md), seção 5. Resumo para o front e o BFF:

| Endpoint | Entrada | Saída |
|---|---|---|
| `POST /api/v1/perguntas` | `{ "pergunta", "produtorId" (opcional) }` | `resposta`, `rota` (`rag` ou `ferramenta`), `fontes` (documentos citados, na rota `rag`), `editais` (editais abertos encontrados, na rota `ferramenta`), `usouCache`, `usouFallback`, `motivoFallback`, `tokens`, `latenciaMs` |
| `GET /api/v1/metricas` | — | perguntas por rota, cache, fallbacks, latência (média, p50, p95), tokens médios, estado do circuito do LLM e tamanho da base |

- Sempre `200` quando o assistente responde, inclusive no fallback (`usouFallback: true`): o front mostra a resposta normalmente e, se quiser, um aviso.
- A tela pode montar cartões a partir de `fontes` (título, link do documento e trecho) e de `editais` (título, prazo, alimento, quantidade e escola).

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

## 9. Vídeo da apresentação

**Formato:** o vídeo roda sem áudio e o grupo explica ao vivo por cima dele. Cada pessoa **grava sozinha os próprios trechos**, no próprio computador, e **narra esses mesmos trechos** na apresentação.

### 9.1 Ponto de partida comum

Todo trecho começa do mesmo estado, para que ninguém dependa da gravação de outra pessoa:

1. Sistema subido com os bancos de negócio limpos. **Não usar `docker compose down -v`**: ele apaga também o modelo do Ollama (alguns GB) e a base vetorial do assistente. Os comandos certos estão no início de [`scripts/dados-demonstracao.py`](../../scripts/dados-demonstracao.py). Para zerar as métricas e o cache do assistente sem tocar na base vetorial (no PowerShell): `docker compose exec pg-assistente sh -c 'psql -U $POSTGRES_USER -d $POSTGRES_DB -c ''TRUNCATE registro_pergunta, cache_resposta;'''`.
2. Script de dados de demonstração (D-09, [`scripts/dados-demonstracao.py`](../../scripts/dados-demonstracao.py)) executado. Ele cria:
   - uma prefeitura, escolas e produtores com ofertas;
   - **um edital publicado com propostas recebidas, pronto para homologar** (trecho 3);
   - **uma escola sem capacidade logística** e uma proposta para ela, pronta para homologar (trecho 4);
   - compras já existentes, para o acompanhamento ter conteúdo (trecho 5);
   - os documentos do PNAE já ingeridos na base vetorial (trechos 6 e 7).
3. Modelo do Ollama aquecido: uma pergunta de teste antes de gravar, porque a primeira resposta é mais lenta.

### 9.2 Trechos

| # | Trecho | Grava e narra | O que aparece na tela | Duração | Item da avaliação |
|---|---|---|---|---|---|
| 1 | Abertura e arquitetura | Daniel | Diagrama geral ([`09-visao-geral-arquitetura.md`](../parte2/09-visao-geral-arquitetura.md)) e a tabela da seção 9.4 | ~1,5 min | Contexto |
| 2 | Sistema no ar, fluxo e BFF | Daniel | `docker compose ps` com tudo *healthy* → pelo front, a prefeitura publica um edital e o produtor envia uma proposta → acesso sem login recusado (`401`) → dashboard da prefeitura e tela inicial do produtor lado a lado (BFFs com respostas diferentes) | ~3 min | Ponta a ponta (20%) |
| 3 | SAGA: caminho feliz | José | Homologação → painel `/demo` com a linha do tempo: demanda ✓ → oferta ✓ → entrega ✓ → compra confirmada | ~1,5 min | SAGA (20%) |
| 4 | SAGA: falha e compensação | José | **O clique que provoca a falha** (homologar para a escola sem capacidade) → linha do tempo: entrega ✗ → oferta liberada → demanda liberada → compra cancelada → terminal com o saldo devolvido no banco de cada serviço | ~2,5 min | SAGA (20%) + bancos separados |
| 5 | CQRS | Camily | Acompanhamento antes da escrita → a escrita → a mesma tela atualizada → consulta na tabela de leitura | ~1,5 min | CQRS (10%) |
| 6 | Assistente: RAG e tool | Camily | Pergunta sobre o PNAE → resposta com as fontes → "tem edital aberto para arroz?" → a tool traz editais reais | ~2 min | RAG (20%) + LangChain (10%) |
| 7 | Assistente: resiliência e números | Camily | Pergunta repetida vinda do cache → `docker compose stop ollama` → nova pergunta respondida pelo fallback → painel de métricas → tabela da avaliação das 5 perguntas e da análise de custo | ~2,5 min | LLM resiliente (15%) |

Total aproximado: **14 minutos**. Se for preciso encurtar, reduzir primeiro os trechos 1 e 2. Para equilibrar o tempo de fala, o trecho 1 pode ser dividido: Camily narra a correção da devolutiva e Daniel o restante.

### 9.3 O que cada um grava

#### Daniel — trechos 1 e 2 (~4,5 min)

| Trecho | Tela | O que gravar |
|---|---|---|
| 1. Abertura e arquitetura | Documento | Diagrama geral em [`09-visao-geral-arquitetura.md`](../parte2/09-visao-geral-arquitetura.md) e a tabela da seção 9.4 |
| 2. Fluxo e BFF | Terminal ou Docker Desktop | Contêineres no ar (`docker compose ps`) |
| | Front | Prefeitura publicando um edital; produtor enviando uma proposta |
| | Navegador (F12, aba Network) ou terminal (`curl`) | Acesso sem login recusado com `401` |
| | Front | Dashboard da prefeitura e tela inicial do produtor, lado a lado |

**Preparar antes:** o script de dados (D-09) e as duas áreas do front abertas em abas separadas.

#### José — trechos 3 e 4 (~4 min)

| Trecho | Tela | O que gravar |
|---|---|---|
| 3. SAGA: caminho feliz | Front | Homologação e linha do tempo no painel `/demo` até a compra confirmada |
| 4. SAGA: falha | Front | O clique que provoca a falha (escola sem capacidade) e a linha do tempo com as compensações |
| | Terminal | Consulta no banco de cada serviço mostrando o saldo e a produção devolvidos (bancos separados) |

**Preparar antes:** os comandos SQL de cada banco num arquivo de texto, prontos para copiar.

#### Camily — trechos 5, 6 e 7 (~6 min)

| Trecho | Tela | O que gravar |
|---|---|---|
| 5. CQRS | Front | Acompanhamento antes da escrita, a escrita e a mesma tela atualizada |
| | Terminal (opcional) | Consulta na tabela de leitura `acompanhamento_compra` |
| 6. RAG e tool | Front | Pergunta sobre o PNAE com as fontes; pergunta sobre editais abertos com a tool |
| 7. Resiliência e números | Front | Pergunta repetida vinda do cache |
| | Terminal ou Docker Desktop | Parar o Ollama (`docker compose stop ollama`) |
| | Front | Nova pergunta respondida pelo fallback; painel de métricas |
| | Documento | Tabela da avaliação das 5 perguntas e análise de custo |

**Preparar antes:** modelo aquecido, perguntas de teste escritas num arquivo e os documentos de avaliação e custo prontos.

### 9.4 O que mudou na arquitetura desde a Parte 3 (trecho 1)

| Parte 3 | Parte 4 |
|---|---|
| 13 contêineres | Mais 4: `frontend`, `assistente`, `pg-assistente` e `ollama` |
| RabbitMQ no ar, sem uso | Transportando a SAGA e os eventos do CQRS |
| SAGA, outbox e CQRS só projetados | Implementados e demonstrados |
| Sem diagrama geral | Visão geral e SAGA aplicada (correção da devolutiva) |
| Sem interface | Portal da prefeitura, app do produtor e painel de demonstração |
| Redes: borda, aplicação, mensageria e dados | Mais `ia` (assistente ↔ Ollama) e `dados-assistente` |

### 9.5 Como gravar

1. **Gravação de tela:** Win + Alt + R (Xbox Game Bar, já vem no Windows) ou OBS, em 1080p.
2. **Fonte grande:** zoom no navegador (Ctrl + `+`) e no terminal.
3. **Com pausas:** parar 3 a 5 segundos em cada resultado importante (resposta da API, passo da SAGA mudando). É nessa pausa que a explicação ao vivo acontece.
4. **Começar do ponto comum** (seção 9.1) antes de cada trecho.
5. **Nome dos arquivos:** `parte4-01-abertura.mp4`, `parte4-02-fluxo.mp4`, `parte4-03-saga-sucesso.mp4`, `parte4-04-saga-falha.mp4`, `parte4-05-cqrs.mp4`, `parte4-06-rag.mp4`, `parte4-07-resiliencia.mp4`.
6. **Montagem:** juntar no Clipchamp (vem no Windows) ou tocar os arquivos em sequência.
7. **Sem segredos na tela:** nada de `.env`, `docker compose config` sem `--quiet` ou `docker inspect` completo.

### 9.6 Na apresentação

- Quem gravou o trecho é quem narra.
- Manter o vídeo dividido por trechos, ou com marcações de tempo, para voltar rápido a um ponto quando o professor perguntar.
- Cada um precisa saber explicar os trechos dos outros, porque a arguição é nominal.
- Depois da apresentação, colocar o vídeo final no repositório e o link no README, como na Parte 3.
