# Imagem PostgreSQL do CampoConecta, usada por todas as instâncias
# (pg-editais, pg-ofertas, pg-compras, pg-entregas e pg-assistente).
# Mesma receita, contêineres, volumes e redes separados: o isolamento está nos
# dados e na rede, não em ter receitas diferentes.
#
# Customização em relação à imagem oficial:
#  - script de inicialização que cria o usuário da aplicação (app_<serviço>),
#    sem superusuário, dono apenas do próprio banco (princípio do menor privilégio);
#  - script que instala extensões pedidas em EXTENSOES (ex.: vector, no pg-assistente);
#  - parâmetros do servidor: limite de conexões, fuso e log de consultas lentas;
#  - healthcheck embutido (pg_isready).
#
# IMAGEM_BASE permite trocar só a base: os bancos de domínio usam postgres:16-alpine,
# e o pg-assistente usa a imagem com a extensão pgvector já compilada.

ARG IMAGEM_BASE=postgres:16-alpine
FROM ${IMAGEM_BASE}

COPY --chmod=0755 init/01-usuario-aplicacao.sh init/02-extensoes.sh /docker-entrypoint-initdb.d/

# TCP só fica disponível no servidor definitivo, após os scripts de init.
# O servidor temporário do entrypoint aceita socket local antes dessa etapa.
HEALTHCHECK --interval=5s --timeout=3s --start-period=60s --retries=12 \
  CMD pg_isready -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" || exit 1

CMD ["postgres", \
     "-c", "max_connections=50", \
     "-c", "timezone=America/Sao_Paulo", \
     "-c", "log_min_duration_statement=500", \
     "-c", "log_connections=on"]
