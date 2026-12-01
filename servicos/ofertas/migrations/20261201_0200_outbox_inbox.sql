-- Outbox transacional e inbox idempotente (docs/parte2/02-dados-outbox.md §7 e §8).
-- Toda mensagem é gravada na mesma transação do efeito local; o relay publica no RabbitMQ
-- com publisher confirm, e os consumidores deduplicam por (fila, message_id) na mesma transação.

CREATE TABLE outbox (
    id                bigserial PRIMARY KEY,
    message_id        uuid        NOT NULL UNIQUE,
    exchange          text        NOT NULL,
    routing_key       text        NOT NULL,
    type              text        NOT NULL,
    schema_version    integer     NOT NULL DEFAULT 1,
    aggregate_id      uuid        NOT NULL,
    aggregate_version integer     NOT NULL,
    correlation_id    uuid        NOT NULL,
    causation_id      uuid        NOT NULL,
    saga_id           uuid,
    operation_id      uuid,
    payload           jsonb       NOT NULL,
    occurred_at       timestamptz NOT NULL DEFAULT now(),
    published_at      timestamptz,
    attempts          integer     NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at   timestamptz NOT NULL DEFAULT now(),
    ultimo_erro       text,
    status            text        NOT NULL DEFAULT 'PENDENTE'
                      CHECK (status IN ('PENDENTE', 'PUBLICADA', 'FALHA'))
);

CREATE INDEX outbox_pendentes_idx
    ON outbox (status, next_attempt_at, id)
    WHERE status = 'PENDENTE';
CREATE INDEX outbox_agregado_idx
    ON outbox (aggregate_id, aggregate_version);

CREATE TABLE inbox (
    fila          text        NOT NULL,
    message_id    uuid        NOT NULL,
    type          text        NOT NULL,
    consumido_em  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (fila, message_id)
);

CREATE INDEX inbox_consumido_em_idx ON inbox (consumido_em);
