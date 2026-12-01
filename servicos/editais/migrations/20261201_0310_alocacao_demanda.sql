-- Alocações de demanda feitas pela SAGA (AlocarDemanda / LiberarDemanda, J-06).

CREATE TABLE alocacao_demanda (
    id              uuid PRIMARY KEY,
    item_edital_id  uuid          NOT NULL REFERENCES item_edital (id),
    compra_id       uuid          NOT NULL,
    operation_id    uuid          NOT NULL,
    quantidade      numeric(14,2) NOT NULL CHECK (quantidade > 0),
    status          text          NOT NULL DEFAULT 'ATIVA'
                    CHECK (status IN ('ATIVA', 'LIBERADA')),
    criado_em       timestamptz   NOT NULL DEFAULT now(),
    liberado_em     timestamptz,
    CONSTRAINT alocacao_demanda_operacao_unica UNIQUE (compra_id, operation_id)
);

CREATE INDEX alocacao_demanda_item_idx ON alocacao_demanda (item_edital_id);
CREATE INDEX alocacao_demanda_compra_idx ON alocacao_demanda (compra_id);

-- Registra compensações que chegaram antes do comando original (05-saga.md §9.3a).
CREATE TABLE operacao_cancelada (
    compra_id     uuid        NOT NULL,
    operation_id  uuid        NOT NULL,
    criado_em     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (compra_id, operation_id)
);
