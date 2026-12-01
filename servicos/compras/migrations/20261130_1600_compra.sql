-- Compra: compromisso comercial criado na homologação do plano de alocação.
-- Modelo de dados da Parte 2: docs/parte2/02-dados-outbox.md §3.3.
-- Criada junto com os endpoints de consulta (C-13); a homologação insere aqui (J-04)
-- e a SAGA atualiza o status (J-05).
-- Referências externas (edital, item, produtor, oferta, escola) são UUIDs, sem FK entre bancos.

CREATE TABLE compra (
    id              uuid PRIMARY KEY,
    plano_item_id   uuid          NOT NULL,  -- item do plano que originou a compra (tabela plano_item, J-03)
    proposta_id     uuid          NOT NULL REFERENCES proposta (id),
    edital_id       uuid          NOT NULL,
    item_edital_id  uuid          NOT NULL,
    produtor_id     uuid          NOT NULL,
    oferta_id       uuid          NOT NULL,
    escola_id       uuid          NOT NULL,
    quantidade      numeric(14,2) NOT NULL CHECK (quantidade > 0),
    unidade         text          NOT NULL,
    preco_unitario  numeric(14,2) NOT NULL CHECK (preco_unitario >= 0),
    moeda           char(3)       NOT NULL,
    -- Snapshot imutável (editalTitulo, escolaId, escolaNome, produtorNome, produto, snapshotAt):
    -- permite exibir a compra sem consultar outros serviços; nunca decide saldo nem pagamento.
    snapshot        jsonb         NOT NULL,
    status          text          NOT NULL DEFAULT 'PENDENTE'
                    CHECK (status IN ('PENDENTE', 'CONFIRMADA', 'RECEBIDA', 'CANCELADA')),
    versao          integer       NOT NULL DEFAULT 1,
    criado_em       timestamptz   NOT NULL DEFAULT now(),
    atualizado_em   timestamptz   NOT NULL DEFAULT now(),
    -- Um item do plano gera no máximo uma compra, mesmo se a homologação for repetida.
    CONSTRAINT compra_plano_item_unico UNIQUE (plano_item_id)
);
CREATE INDEX compra_status_idx ON compra (status);
CREATE INDEX compra_edital_idx ON compra (edital_id);
CREATE INDEX compra_produtor_idx ON compra (produtor_id);
CREATE INDEX compra_escola_idx ON compra (escola_id);
