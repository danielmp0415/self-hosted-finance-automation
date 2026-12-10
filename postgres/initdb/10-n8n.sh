#!/bin/sh
# Se ejecuta UNA sola vez, cuando el volumen postgres-data está vacío.
# Crea el usuario y la base de n8n, y cierra el acceso por defecto (PUBLIC)
# para que cada usuario solo pueda conectarse a su propia base.
set -eu

: "${N8N_DB_PASSWORD:?N8N_DB_PASSWORD no está definido}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v n8n_pw="$N8N_DB_PASSWORD" -v sure_db="$POSTGRES_DB" <<'EOSQL'
CREATE ROLE n8n LOGIN PASSWORD :'n8n_pw';
CREATE DATABASE n8n OWNER n8n;
REVOKE ALL ON DATABASE n8n FROM PUBLIC;
REVOKE ALL ON DATABASE :"sure_db" FROM PUBLIC;
EOSQL

echo "init: base 'n8n' creada y acceso PUBLIC revocado"
