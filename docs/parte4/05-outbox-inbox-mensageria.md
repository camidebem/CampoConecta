# Outbox transacional, inbox e consumidor reutilizável (J-01 e J-02)

Implementação base de mensageria confiável nos quatro serviços de domínio (`editais`, `ofertas`, `compras` e `entregas`), seguindo [`docs/parte2/02-dados-outbox.md`](../parte2/02-dados-outbox.md) §7–§9 e [`docs/parte2/06-mensagens.md`](../parte2/06-mensagens.md).

## 1. Tabelas criadas

Em cada um dos quatro bancos (`20261201_0200_outbox_inbox.sql`):

- `outbox`: registra comandos, respostas e eventos **na mesma transação local** da alteração de negócio. Possui índice parcial `(status, next_attempt_at, id) WHERE status = 'PENDENTE'` para o relay e `(aggregate_id, aggregate_version)` para rastreio por agregado.
- `inbox`: chave primária `(fila, message_id)` gravada **na mesma transação** do efeito do consumidor.

Em `compras` (`20261201_0210_saga.sql`):

- `saga_compra`: estado persistido da SAGA (`compra_id` único e `estado` em `EM_ANDAMENTO`, `COMPENSANDO`, `CONCLUIDA`, `CANCELADA`) — lido por `GET /compras` e `GET /compras/{id}` (`C-03`) para expor `estadoSaga`.
- `saga_operacao`: histórico ordenado de comandos de execução e compensação — lido por `GET /compras/{id}/saga` (`J-09`).

## 2. Como publicar pelo outbox (`app/outbox.py`)

Sempre dentro do bloco `with db.conexao() as conn:` da alteração de negócio:

```python
from . import outbox

# Comando da SAGA (exchange campoconecta.comandos, routing_key "<destino>.<Comando>")
outbox.registrar_comando(
    conn,
    servico_destino="editais",
    tipo="AlocarDemanda",
    aggregate_id=compra_id,
    aggregate_version=versao_compra,
    correlation_id=correlation_id,
    causation_id=causation_id,
    saga_id=saga_id,
    operation_id=operation_id,
    payload={...},
)

# Evento ou resposta (exchange campoconecta.eventos, routing_key "<emissor>.<Tipo>")
outbox.registrar_evento(
    conn,
    servico_emissor="compras",
    tipo="CompraCriada",
    aggregate_id=compra_id,
    aggregate_version=versao_compra,
    correlation_id=correlation_id,
    causation_id=causation_id,
    payload={...},
)
```

O `RelayOutbox` sobe automaticamente no `lifespan` de cada serviço quando `RABBITMQ_URL` está definida:

- busca lotes com `FOR UPDATE SKIP LOCKED` a cada `OUTBOX_POLL_INTERVAL` (padrão `0.5s`);
- publica com `confirm_delivery()` (*publisher confirm*) e `delivery_mode=2`;
- em falha, aplica backoff exponencial (`1s, 2s, 4s, 8s, 16s`) com *jitter* de ±20%; após 5 tentativas, marca `status = 'FALHA'` com alerta em log (sem descarte silencioso).

## 3. Como reutilizar o consumidor (`app/mensageria.py`) — guia para C-05

Qualquer consumidor (orquestrador da SAGA, participantes, recebimento ou projetor CQRS `C-05`) registra handlers sobre a mesma classe `Consumidor` e a mesma tabela `inbox`:

```python
from .mensageria import Consumidor, ErroPermanente, ErroTransitorio
from .outbox import EXCHANGE_EVENTOS

consumidor = Consumidor(
    rabbitmq_url=config.rabbitmq_url,
    fila="compras.projecao",
    bindings=[(EXCHANGE_EVENTOS, "compras.*")],
)

def ao_criar_compra(conn, envelope):
    # `conn` já está na mesma transação do INSERT em `inbox`.
    # Qualquer exceção desfaz a inbox e a escrita juntas.
    ...

consumidor.registrar("CompraCriada", ao_criar_compra)
consumidor.iniciar()
```

### Semântica de erros e filas auxiliares

| Caso | Ação do consumidor |
|---|---|
| Sucesso ou `messageId` já presente na `inbox` | `COMMIT` (se novo) e `basic_ack` |
| `ErroPermanente` (JSON/envelope inválido, `type` desconhecido, `schemaVersion` não suportada) | Publica direto em `campoconecta.dlq` → `<fila>.dlq` e dá `ack` |
| `ErroTransitorio`, falha de banco/pool/timeout ou erro de execução | Publica em `<fila>.retry.1` .. `<fila>.retry.5` com TTL (`1s, 2s, 4s, 8s, 16s` ±20%) que retorna para `<fila>` via `campoconecta.retry`; esgotadas as 5 tentativas, envia para `<fila>.dlq` |
