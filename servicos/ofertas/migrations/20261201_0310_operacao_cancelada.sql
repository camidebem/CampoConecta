-- Registra compensações que chegaram antes do comando original (05-saga.md §9.3a).
CREATE TABLE operacao_cancelada (
    compra_id     uuid        NOT NULL,
    operation_id  uuid        NOT NULL,
    criado_em     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (compra_id, operation_id)
);
