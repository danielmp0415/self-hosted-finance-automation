#!/bin/sh
# Crea .env a partir de .env.example y rellena los secretos vacíos con valores
# aleatorios. No toca un .env existente (para no cambiar claves con datos).
# Funciona en cualquier shell POSIX. Uso: sh scripts/init-env.sh
set -eu

cd "$(dirname "$0")/.."

if [ -e .env ]; then
  echo "Ya existe .env; no se modifica. (Bórralo a mano solo si es una instalación nueva sin datos.)" >&2
  exit 1
fi
command -v openssl >/dev/null 2>&1 || { echo "Falta openssl" >&2; exit 1; }

umask 077
tmp=$(mktemp .env.XXXXXX)
trap 'rm -f "$tmp"' EXIT

while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    SECRET_KEY_BASE=)                              line="SECRET_KEY_BASE=$(openssl rand -hex 64)" ;;
    POSTGRES_PASSWORD=)                            line="POSTGRES_PASSWORD=$(openssl rand -hex 24)" ;;
    ACTIVE_RECORD_ENCRYPTION_PRIMARY_KEY=)         line="ACTIVE_RECORD_ENCRYPTION_PRIMARY_KEY=$(openssl rand -hex 32)" ;;
    ACTIVE_RECORD_ENCRYPTION_DETERMINISTIC_KEY=)   line="ACTIVE_RECORD_ENCRYPTION_DETERMINISTIC_KEY=$(openssl rand -hex 32)" ;;
    ACTIVE_RECORD_ENCRYPTION_KEY_DERIVATION_SALT=) line="ACTIVE_RECORD_ENCRYPTION_KEY_DERIVATION_SALT=$(openssl rand -hex 32)" ;;
    N8N_DB_PASSWORD=)                              line="N8N_DB_PASSWORD=$(openssl rand -hex 24)" ;;
    N8N_ENCRYPTION_KEY=)                           line="N8N_ENCRYPTION_KEY=$(openssl rand -hex 32)" ;;
    RESTIC_PASSWORD=)                              line="RESTIC_PASSWORD=$(openssl rand -base64 36 | tr -d '\n/+=')" ;;
  esac
  printf '%s\n' "$line" >> "$tmp"
done < .env.example

mv "$tmp" .env
trap - EXIT
chmod 600 .env
echo "Creado .env con secretos nuevos (permisos 600)."
echo "Siguiente: completa RESTIC_REPOSITORY y sus credenciales, y guarda el .env en un gestor de contraseñas."
