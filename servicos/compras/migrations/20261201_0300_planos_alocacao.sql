-- Planos de alocação e registro de retirada de propostas (J-03 e J-09).
-- Modelo em docs/parte2/02-dados-outbox.md §3.3 e regras do ADR 0006.

ALTER TABLE proposta
    ADD COLUMN IF NOT EXISTS motivo_retirada text,
    ADD COLUMN IF NOT EXISTS retirada_em timestamptz;

CREATE TABLE plano_alocacao (
    id                  uuid PRIMARY KEY,
    edital_id           uuid        NOT NULL,
    prefeitura_id       uuid        NOT NULL,
    gestor_id           uuid        NOT NULL,
    prazo_entrega       timestamptz NOT NULL,
    criterios_snapshot  jsonb       NOT NULL,
    snapshot_at         timestamptz NOT NULL,
    status              text        NOT NULL DEFAULT 'SUGERIDO'
                        CHECK (status IN ('SUGERIDO', 'HOMOLOGADO')),
    versao              integer     NOT NULL DEFAULT 1,
    criado_em           timestamptz NOT NULL DEFAULT now(),
    atualizado_em       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX plano_alocacao_edital_idx ON plano_alocacao (edital_id);
CREATE INDEX plano_alocacao_status_idx ON plano_alocacao (status);

CREATE TABLE plano_item (
    id              uuid PRIMARY KEY,
    plano_id        uuid          NOT NULL REFERENCES plano_alocacao (id) ON DELETE CASCADE,
    proposta_id     uuid          NOT NULL REFERENCES proposta (id),
    item_edital_id  uuid          NOT NULL,
    quantidade      numeric(14,2) NOT NULL CHECK (quantidade > 0),
    unidade         text          NOT NULL,
    status          text          NOT NULL DEFAULT 'PENDENTE'
                    CHECK (status IN ('PENDENTE', 'HOMOLOGADO', 'EXCLUIDO')),
    compra_id       uuid,
    ordem           integer       NOT NULL DEFAULT 1,
    CONSTRAINT plano_item_proposta_unica UNIQUE (plano_id, proposta_id)
);

CREATE INDEX plano_item_plano_idx ON plano_item (plano_id, ordem);
CREATE INDEX plano_item_proposta_idx ON plano_item (proposta_id);
