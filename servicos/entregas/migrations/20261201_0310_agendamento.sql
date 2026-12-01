-- Agendamentos logísticos criados pela SAGA (AgendarEntrega / CancelarAgendamento, J-06).

CREATE TABLE agendamento (
    id              uuid PRIMARY KEY,
    compra_id       uuid          NOT NULL,
    operation_id    uuid          NOT NULL,
    capacidade_id   uuid          NOT NULL REFERENCES capacidade_logistica (id),
    escola_id       uuid          NOT NULL,
    janela_inicio   timestamptz   NOT NULL,
    janela_fim      timestamptz   NOT NULL,
    quantidade_kg   numeric(14,2) NOT NULL CHECK (quantidade_kg > 0),
    status          text          NOT NULL DEFAULT 'ATIVO'
                    CHECK (status IN ('ATIVO', 'CANCELADO')),
    criado_em       timestamptz   NOT NULL DEFAULT now(),
    cancelado_em    timestamptz,
    CONSTRAINT agendamento_operacao_unica UNIQUE (compra_id, operation_id)
);

CREATE INDEX agendamento_compra_idx ON agendamento (compra_id);
CREATE INDEX agendamento_capacidade_idx ON agendamento (capacidade_id);

-- Registra compensações que chegaram antes do comando original (05-saga.md §9.3a).
CREATE TABLE operacao_cancelada (
    compra_id     uuid        NOT NULL,
    operation_id  uuid        NOT NULL,
    criado_em     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (compra_id, operation_id)
);
