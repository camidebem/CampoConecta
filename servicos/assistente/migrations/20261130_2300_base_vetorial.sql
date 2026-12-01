-- Base vetorial do RAG (C-07): documentos da base de conhecimento e seus trechos com embeddings.

CREATE TABLE documento (
    id             uuid PRIMARY KEY,
    nome           text        NOT NULL UNIQUE,  -- nome do arquivo em conhecimento/
    titulo         text        NOT NULL,
    fonte_url      text        NOT NULL,
    prioridade     integer     NOT NULL CHECK (prioridade BETWEEN 1 AND 3),  -- 1 lei, 2 norma, 3 guia
    observacao     text,
    hash_conteudo  text        NOT NULL,  -- só reingere o documento quando o arquivo muda
    total_trechos  integer     NOT NULL,
    ingerido_em    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE trecho (
    id            bigserial PRIMARY KEY,
    documento_id  uuid    NOT NULL REFERENCES documento (id) ON DELETE CASCADE,
    ordem         integer NOT NULL,
    conteudo      text    NOT NULL,
    -- 1024 dimensões: tamanho do vetor do modelo bge-m3. Trocar de modelo exige recriar a base.
    embedding     vector(1024) NOT NULL,
    UNIQUE (documento_id, ordem)
);

-- Índice aproximado para busca por similaridade de cosseno (operador <=>).
CREATE INDEX trecho_embedding_idx ON trecho USING hnsw (embedding vector_cosine_ops);
