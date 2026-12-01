-- CQRS (C-05): modelo de LEITURA do acompanhamento de compras (docs/parte2/03-cqrs.md §3).
-- Desnormalizado e alimentado só pelos eventos de Compras, pelo projetor (app/projecao.py).
-- Nenhuma decisão de negócio lê esta tabela: escrita e autorização usam compra e saga_compra.

CREATE TABLE acompanhamento_compra (
    compra_id         uuid PRIMARY KEY,
    edital_id         uuid          NOT NULL,
    edital_titulo     text          NOT NULL,
    produtor_id       uuid          NOT NULL,
    produtor_nome     text          NOT NULL,
    escola_id         uuid          NOT NULL,
    escola_nome       text          NOT NULL,
    produto           text          NOT NULL,
    quantidade        numeric(14,2) NOT NULL,
    unidade           text          NOT NULL,
    status            text          NOT NULL
                      CHECK (status IN ('PENDENTE', 'CONFIRMADA', 'RECEBIDA', 'CANCELADA')),
    etapa_saga        text          NOT NULL
                      CHECK (etapa_saga IN ('EM_ANDAMENTO', 'COMPENSANDO', 'CONCLUIDA', 'CANCELADA')),
    entrega_id        uuid,                       -- preenchida quando a entrega é agendada
    entrega_status    text CHECK (entrega_status IN ('AGENDADA', 'RECEBIDA', 'CANCELADA')),
    entrega_data      date,
    pagamento_status  text          NOT NULL DEFAULT 'AGUARDANDO_RECEBIMENTO'
                      CHECK (pagamento_status IN ('AGUARDANDO_RECEBIMENTO', 'LIBERADO')),
    versao            integer       NOT NULL,     -- maior aggregateVersion aplicada
    updated_at        timestamptz   NOT NULL DEFAULT now()
);

-- Índices de leitura previstos em 03-cqrs.md §3.
CREATE INDEX acompanhamento_compra_status_idx ON acompanhamento_compra (status);
CREATE INDEX acompanhamento_compra_escola_idx ON acompanhamento_compra (escola_id);
CREATE INDEX acompanhamento_compra_produtor_idx ON acompanhamento_compra (produtor_id);
CREATE INDEX acompanhamento_compra_atualizado_idx ON acompanhamento_compra (updated_at);
