-- Serviço Assistente — esquema inicial.
-- A extensão pgvector é instalada pelo admin na criação do banco (infra/postgres/init/02-extensoes.sh),
-- porque criar extensão exige superusuário e as migrações rodam com o usuário da aplicação.
-- Aqui só conferimos que ela está disponível; as tabelas da base vetorial entram com o RAG (C-07).

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        RAISE EXCEPTION 'Extensão pgvector ausente: defina EXTENSOES=vector no pg-assistente e recrie o volume.';
    END IF;
END
$$;
