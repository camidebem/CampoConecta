-- Liberações de pagamento registradas após EntregaRecebida (J-10).
-- UNIQUE (compra_id) garante no banco que nenhuma compra libera pagamento duas vezes.
CREATE TABLE liberacao_pagamento (
    id           uuid PRIMARY KEY,
    compra_id    uuid          NOT NULL UNIQUE REFERENCES compra (id),
    valor        numeric(14,2) NOT NULL CHECK (valor >= 0),
    moeda        char(3)       NOT NULL,
    liberado_em  timestamptz   NOT NULL DEFAULT now()
);
