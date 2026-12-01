-- Confirmações de recebimento registradas pelas escolas (J-10).
CREATE TABLE confirmacao_recebimento (
    id              uuid PRIMARY KEY,
    entrega_id      uuid        NOT NULL UNIQUE REFERENCES entrega (id),
    confirmado_por  uuid        NOT NULL,
    confirmado_em   timestamptz NOT NULL DEFAULT now()
);
