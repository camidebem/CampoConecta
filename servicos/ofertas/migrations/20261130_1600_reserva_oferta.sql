-- Reservas de produção feitas pela SAGA (comandos ReservarOferta e LiberarOferta).
-- Modelo de dados da Parte 2: docs/parte2/02-dados-outbox.md §3.2.
-- Criada junto com GET /reservas/{id} (C-13); a SAGA grava aqui (J-06).

CREATE TABLE reserva_oferta (
    id            uuid PRIMARY KEY,
    oferta_id     uuid          NOT NULL REFERENCES oferta (id),
    compra_id     uuid          NOT NULL,  -- referência externa (Compras): sem FK entre bancos
    operation_id  uuid          NOT NULL,  -- passo da SAGA que criou a reserva
    quantidade    numeric(14,2) NOT NULL CHECK (quantidade > 0),
    status        text          NOT NULL DEFAULT 'ATIVA'
                  CHECK (status IN ('ATIVA', 'LIBERADA')),
    criado_em     timestamptz   NOT NULL DEFAULT now(),
    liberado_em   timestamptz,
    -- Reentrega do mesmo comando não cria uma segunda reserva (idempotência da SAGA).
    CONSTRAINT reserva_oferta_operacao_unica UNIQUE (compra_id, operation_id)
);
CREATE INDEX reserva_oferta_oferta_idx ON reserva_oferta (oferta_id);
CREATE INDEX reserva_oferta_compra_idx ON reserva_oferta (compra_id);
