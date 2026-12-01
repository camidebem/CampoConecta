-- Entrega de uma compra numa escola.
-- Modelo de dados da Parte 2: docs/parte2/02-dados-outbox.md §3.4.
-- Criada junto com GET /entregas (C-13); o agendamento da SAGA insere aqui (J-06)
-- e o recebimento atualiza o status (J-10).
--
-- produtor_id e a janela ficam também na entrega, e não só no agendamento,
-- para a consulta devolver o contrato completo sem depender de outra tabela.

CREATE TABLE entrega (
    id              uuid PRIMARY KEY,
    compra_id       uuid        NOT NULL,  -- referência externa (Compras)
    escola_id       uuid        NOT NULL,  -- referência externa (Editais)
    produtor_id     uuid        NOT NULL,  -- referência externa (Ofertas)
    agendamento_id  uuid        NOT NULL,  -- agendamento que reservou a capacidade (tabela agendamento, J-06)
    janela_inicio   timestamptz NOT NULL,
    janela_fim      timestamptz NOT NULL,
    status          text        NOT NULL DEFAULT 'AGENDADA'
                    CHECK (status IN ('AGENDADA', 'RECEBIDA', 'CANCELADA')),
    recebido_em     timestamptz,
    recebido_por    uuid,
    criado_em       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT entrega_compra_unica UNIQUE (compra_id),
    CHECK (janela_inicio < janela_fim),
    -- Uma entrega recebida sempre registra quando foi recebida.
    CHECK (status <> 'RECEBIDA' OR recebido_em IS NOT NULL)
);
CREATE INDEX entrega_escola_idx ON entrega (escola_id);
CREATE INDEX entrega_produtor_idx ON entrega (produtor_id);
CREATE INDEX entrega_janela_idx ON entrega (janela_inicio);
