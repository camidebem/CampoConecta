-- Resiliência e métricas do assistente (C-09 e C-10).

-- Cache por chave: mesma pergunta (normalizada), mesmo modo e mesmo produtor -> mesma resposta.
-- Só respostas completas do modelo entram no cache; respostas de fallback não.
CREATE TABLE cache_resposta (
    chave       text PRIMARY KEY,           -- sha256 da pergunta normalizada + modo + produtor
    rota        text        NOT NULL,       -- rag, ferramenta ou sem_recuperacao
    resposta    jsonb       NOT NULL,
    criado_em   timestamptz NOT NULL DEFAULT now(),
    expira_em   timestamptz NOT NULL,
    acertos     integer     NOT NULL DEFAULT 0
);
CREATE INDEX cache_resposta_expira_idx ON cache_resposta (expira_em);

-- Uma linha por pergunta respondida: base do GET /metricas e da análise de latência (C-12).
CREATE TABLE registro_pergunta (
    id               bigserial PRIMARY KEY,
    criado_em        timestamptz NOT NULL DEFAULT now(),
    rota             text        NOT NULL CHECK (rota IN ('rag', 'ferramenta', 'sem_recuperacao')),
    usou_cache       boolean     NOT NULL,
    usou_fallback    boolean     NOT NULL,
    motivo_fallback  text,
    latencia_ms      integer     NOT NULL,
    tokens_entrada   integer,                -- contagem informada pelo Ollama (análise de custo)
    tokens_saida     integer
);
CREATE INDEX registro_pergunta_criado_idx ON registro_pergunta (criado_em);

-- Fallback sem o modelo de embeddings: busca por palavras (texto completo em português).
CREATE INDEX trecho_texto_idx ON trecho USING gin (to_tsvector('portuguese', conteudo));
