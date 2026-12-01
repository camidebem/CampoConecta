-- Estado persistido da SAGA orquestrada de confirmação de compra
-- (docs/parte2/02-dados-outbox.md §3.3, docs/parte2/05-saga.md §4 e plano-parte4.md §7.1).
--
-- GET /compras e GET /compras/{id} (C-03) leem `estado` desta tabela como `estadoSaga`.
-- GET /compras/{id}/saga (J-09) lê a linha do tempo registrada em `saga_operacao`.

CREATE TABLE saga_compra (
    id                 uuid PRIMARY KEY,
    compra_id          uuid        NOT NULL UNIQUE REFERENCES compra (id),
    estado             text        NOT NULL DEFAULT 'EM_ANDAMENTO'
                       CHECK (estado IN ('EM_ANDAMENTO', 'COMPENSANDO', 'CONCLUIDA', 'CANCELADA')),
    passo_atual        text        NOT NULL,
    proximo_comando    text,
    passos_concluidos  jsonb       NOT NULL DEFAULT '[]'::jsonb,
    motivo_falha       text,
    tentativas         integer     NOT NULL DEFAULT 0 CHECK (tentativas >= 0),
    prazo_resposta     timestamptz,
    prazo_entrega      timestamptz,
    versao             integer     NOT NULL DEFAULT 1,
    criado_em          timestamptz NOT NULL DEFAULT now(),
    atualizado_em      timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX saga_compra_estado_prazo_idx
    ON saga_compra (estado, prazo_resposta)
    WHERE estado IN ('EM_ANDAMENTO', 'COMPENSANDO');

CREATE TABLE saga_operacao (
    id             uuid PRIMARY KEY,
    saga_id        uuid        NOT NULL REFERENCES saga_compra (id) ON DELETE CASCADE,
    ordem          integer     NOT NULL CHECK (ordem >= 1),
    operation_id   uuid        NOT NULL UNIQUE,
    comando        text        NOT NULL,
    servico        text        NOT NULL,
    tipo           text        NOT NULL CHECK (tipo IN ('EXECUCAO', 'COMPENSACAO')),
    estado         text        NOT NULL DEFAULT 'PENDENTE'
                   CHECK (estado IN ('PENDENTE', 'CONCLUIDO', 'REJEITADO', 'DESCONHECIDO')),
    resposta       jsonb,
    criado_em      timestamptz NOT NULL DEFAULT now(),
    atualizado_em  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT saga_operacao_ordem_unica UNIQUE (saga_id, ordem)
);

CREATE INDEX saga_operacao_saga_idx ON saga_operacao (saga_id, ordem);
