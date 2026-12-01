#!/bin/sh
# Executado SOMENTE na primeira inicialização (volume de dados vazio).
#
# Instala as extensões listadas em EXTENSOES (separadas por vírgula) no banco
# POSTGRES_DB. Criar extensão exige superusuário, por isso acontece aqui, com o
# admin, e não nas migrações do serviço, que rodam com o usuário da aplicação.
# Sem EXTENSOES definida, não faz nada (caso dos bancos de domínio).
set -eu

if [ -z "${EXTENSOES:-}" ]; then
    exit 0
fi

for extensao in $(echo "$EXTENSOES" | tr ',' ' '); do
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
         -c "CREATE EXTENSION IF NOT EXISTS \"$extensao\";"
    echo "Extensão '$extensao' instalada no banco '$POSTGRES_DB'."
done
