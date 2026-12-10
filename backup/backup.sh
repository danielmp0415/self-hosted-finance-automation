#!/usr/bin/env bash
# =============================================================================
# backup.sh — backups cifrados (restic) de Sure + n8n
#
# Qué respalda en cada snapshot:
#   db/globals.sql    roles de Postgres (pg_dumpall --globals-only)
#   db/sure.dump      base de Sure (pg_dump -Fc)
#   db/n8n.dump       base de n8n (pg_dump -Fc)
#   db/manifest.json  versiones, fecha, tamaños
#   volumes/sure-storage, volumes/n8n-data   (volúmenes con nombre, solo lectura)
#   config/           carpeta del proyecto: .env, docker-compose.yml, scripts
#
# Comandos (docker compose run --rm backup <comando>):
#   daemon        bucle: respalda al arrancar si el último correcto tiene más de
#                 BACKUP_MAX_AGE_HOURS, y una vez al día desde BACKUP_HOUR
#   init          crea el repositorio restic (una sola vez)
#   now           backup manual inmediato
#   status        estado del último backup (lo que lee n8n)
#   snapshots     lista de snapshots
#   verify [id]   restaura un snapshot en una carpeta temporal y en bases de
#                 prueba, sin tocar los datos reales
#   check [args]  restic check (p. ej. --read-data-subset=10%)
#   restore [id|latest] [--yes]   restauración real (usar el servicio "restore")
#   test-notify   envía un mensaje de prueba por Telegram
#   restic ...    cualquier comando de restic
# =============================================================================
# shellcheck disable=SC2016,SC2154  # filtros jq y variables dentro de traps
set -Eeuo pipefail

SRC_ROOT=${SRC_ROOT:-/backup-src}
STATE_DIR=${STATE_DIR:-/state}
PROJECT_DIR=${PROJECT_DIR:-/project}
WORK_TMP=${WORK_TMP:-/tmp}
STATUS_FILE="$STATE_DIR/status.json"
LOCK_FILE="$STATE_DIR/.backup.lock"
STAGE="$SRC_ROOT/db"
ERR_FILE="$WORK_TMP/backup-error.txt"
SNAP_FILE="$WORK_TMP/backup-snapshot.txt"

SURE_DB=${SURE_DB:-sure_production}
N8N_DB=${N8N_DB:-n8n}
N8N_DB_USER=${N8N_DB_USER:-n8n}
RESTIC_HOST=${RESTIC_HOST:-finanzas}
BACKUP_HOUR=${BACKUP_HOUR:-13}
BACKUP_MAX_AGE_HOURS=${BACKUP_MAX_AGE_HOURS:-24}
BACKUP_CHECK_INTERVAL_SECONDS=${BACKUP_CHECK_INTERVAL_SECONDS:-600}
KEEP_DAILY=${KEEP_DAILY:-7}
KEEP_WEEKLY=${KEEP_WEEKLY:-4}
KEEP_MONTHLY=${KEEP_MONTHLY:-12}
VOLUMES=(sure-storage n8n-data)

CURRENT_STEP="inicio"
TMP_DIR=""

# ----------------------------------------------------------------- utilidades
log()  { printf '%s [backup] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
warn() { log "AVISO: $*" >&2; }
die()  {
  log "ERROR: $*" >&2
  printf '%s\n' "$*" >> "$ERR_FILE" 2>/dev/null || true
  exit 1
}
step() { CURRENT_STEP="$1"; log "→ $1"; }
iso_now() { date -Iseconds; }

notify() {
  local text="$1"
  if [[ -z "${TELEGRAM_BOT_TOKEN:-}" || -z "${TELEGRAM_CHAT_ID:-}" ]]; then
    log "(Telegram sin configurar; aviso no enviado)"
    return 0
  fi
  curl -fsS -m 20 -o /dev/null \
    --data-urlencode "chat_id=${TELEGRAM_CHAT_ID}" \
    --data-urlencode "text=${text}" \
    "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
    || warn "no se pudo enviar el aviso por Telegram"
}

status_get() {
  [[ -s "$STATUS_FILE" ]] || return 0
  jq -r "$1 // empty" "$STATUS_FILE" 2>/dev/null || true
}

# status_write <args de jq...> <filtro>: aplica el filtro al estado actual
status_write() {
  mkdir -p "$STATE_DIR"
  local cur='{}' tmp
  if [[ -s "$STATUS_FILE" ]] && jq -e . "$STATUS_FILE" >/dev/null 2>&1; then
    cur=$(cat "$STATUS_FILE")
  fi
  tmp=$(mktemp "$STATE_DIR/.status.XXXXXX")
  jq "$@" <<<"$cur" > "$tmp"
  chmod 644 "$tmp"
  mv -f "$tmp" "$STATUS_FILE"
}

require_restic_env() {
  [[ -n "${RESTIC_REPOSITORY:-}" ]] || die "RESTIC_REPOSITORY está vacío en .env (elige B2 o Google Drive)"
  [[ -n "${RESTIC_PASSWORD:-}" ]]   || die "RESTIC_PASSWORD está vacío en .env"
}

# Imprime ok | missing | wrong_password | error  (códigos de salida de restic ≥ 0.17)
repo_state() {
  local rc=0
  restic cat config >/dev/null 2>"$WORK_TMP/restic-cat.err" || rc=$?
  case $rc in
    0)  echo ok ;;
    10) echo missing ;;
    12) echo wrong_password ;;
    *)  # restic < 0.17 no tiene códigos propios: se reconoce por el mensaje
        if grep -q "Is there a repository at the following location" "$WORK_TMP/restic-cat.err"; then
          echo missing
        elif grep -q "wrong password" "$WORK_TMP/restic-cat.err"; then
          echo wrong_password
        else
          echo error
        fi ;;
  esac
}

check_repo() {
  case "$(repo_state)" in
    ok) ;;
    missing)        die "el repositorio restic no existe todavía. Ejecuta: docker compose run --rm backup init" ;;
    wrong_password) die "RESTIC_PASSWORD no corresponde a este repositorio" ;;
    *)              die "no se pudo abrir el repositorio: $(head -n 3 "$WORK_TMP/restic-cat.err" | tr '\n' ' ')" ;;
  esac
}

wait_db() {
  for _ in $(seq 1 30); do
    pg_isready -q -d postgres && return 0
    sleep 2
  done
  die "Postgres ($PGHOST) no responde"
}

# ------------------------------------------------------------------- backup
write_manifest() {
  local trigger=$1 pgver schema
  pgver=$(psql -XAtq -d "$SURE_DB" -c 'show server_version' 2>/dev/null || echo "")
  schema=$(psql -XAtq -d "$SURE_DB" -c 'select max(version) from schema_migrations' 2>/dev/null || echo "")
  jq -n \
    --arg created "$(iso_now)" --arg trigger "$trigger" --arg host "$RESTIC_HOST" \
    --arg sure_tag "${SURE_IMAGE_TAG:-}" --arg n8n_tag "${N8N_IMAGE_TAG:-}" \
    --arg pg "$pgver" --arg schema "$schema" \
    --argjson sure_size "$(stat -c %s "$STAGE/sure.dump")" \
    --argjson n8n_size "$(stat -c %s "$STAGE/n8n.dump")" \
    '{created_at:$created, trigger:$trigger, host:$host,
      sure_image_tag:$sure_tag, n8n_image_tag:$n8n_tag,
      postgres_server_version:$pg, sure_schema_version:$schema,
      dump_bytes:{sure:$sure_size, n8n:$n8n_size}}' > "$STAGE/manifest.json"
}

# Se ejecuta en un subshell: cualquier error termina el subshell y queda anotado.
do_backup() {
  local trigger=$1 out paths=() v snap
  trap 'printf "falló el paso: %s (código %s)\n" "$CURRENT_STEP" "$?" >> "$ERR_FILE"' ERR

  require_restic_env
  step "abriendo el repositorio restic"
  check_repo
  restic unlock >/dev/null 2>&1 || true   # solo elimina bloqueos abandonados

  step "esperando a Postgres"
  wait_db

  step "volcando las bases de datos"
  rm -rf "$STAGE"
  mkdir -p "$STAGE"
  chmod 700 "$STAGE"
  pg_dumpall --globals-only -f "$STAGE/globals.sql"
  pg_dump -Fc -d "$SURE_DB" -f "$STAGE/sure.dump"
  pg_dump -Fc -d "$N8N_DB"  -f "$STAGE/n8n.dump"
  pg_restore -l "$STAGE/sure.dump" >/dev/null
  pg_restore -l "$STAGE/n8n.dump"  >/dev/null
  write_manifest "$trigger"

  step "comprobando volúmenes"
  paths+=("$STAGE")
  for v in "${VOLUMES[@]}"; do
    [[ -d "$SRC_ROOT/volumes/$v" ]] || die "no está montado el volumen $v"
    paths+=("$SRC_ROOT/volumes/$v")
  done
  [[ -f "$SRC_ROOT/config/docker-compose.yml" ]] || die "no está montada la carpeta del proyecto en $SRC_ROOT/config"
  paths+=("$SRC_ROOT/config")

  step "subiendo el snapshot (restic backup)"
  out="$WORK_TMP/restic-backup.json"
  restic backup --json --host "$RESTIC_HOST" --tag "$trigger" \
    --exclude "$SRC_ROOT/config/.git" \
    --exclude "$SRC_ROOT/config/restored-config" \
    "${paths[@]}" > "$out"
  snap=$(jq -r 'select(.message_type=="summary") | .snapshot_id' "$out" | tail -n 1)
  [[ -n "$snap" && "$snap" != null ]] || die "restic no devolvió un snapshot"
  printf '%s\n' "${snap:0:8}" > "$SNAP_FILE"

  step "aplicando retención (${KEEP_DAILY}d/${KEEP_WEEKLY}s/${KEEP_MONTHLY}m)"
  restic forget --host "$RESTIC_HOST" --group-by host \
    --keep-daily "$KEEP_DAILY" --keep-weekly "$KEEP_WEEKLY" --keep-monthly "$KEEP_MONTHLY" \
    --prune

  step "verificando el repositorio (restic check)"
  restic check
  rm -rf "$STAGE"
}

run_backup() {
  local trigger=$1 start end dur rc=0 snap err fails prev
  mkdir -p "$STATE_DIR"
  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    warn "ya hay un backup en curso; se omite este"
    return 1
  fi

  start=$(date +%s)
  : > "$ERR_FILE"
  rm -f "$SNAP_FILE"
  status_write --arg t "$(iso_now)" --argjson e "$start" --arg tr "$trigger" \
    '.last_attempt=$t | .last_attempt_epoch=$e | .last_trigger=$tr | .running=true'

  log "=== backup $trigger iniciado ==="
  ( do_backup "$trigger" ) || rc=$?
  end=$(date +%s)
  dur=$(( end - start ))

  if (( rc == 0 )); then
    snap=$(cat "$SNAP_FILE")
    prev=$(status_get .consecutive_failures); prev=${prev:-0}
    status_write --arg t "$(iso_now)" --argjson e "$end" --arg s "$snap" --argjson d "$dur" \
      '.running=false | .last_result="ok" | .last_success=$t | .last_success_epoch=$e
       | .last_snapshot=$s | .last_duration_s=$d | .consecutive_failures=0 | .last_error=null'
    log "=== backup correcto: snapshot $snap en ${dur}s ==="
    if (( prev > 0 )); then
      notify "✅ Backup de finanzas correcto otra vez (snapshot $snap) después de $prev fallo(s)."
    fi
  else
    err=$(grep -v '^$' "$ERR_FILE" 2>/dev/null | tail -n 3 | tr '\n' ' ' || true)
    [[ -n "$err" ]] || err="código de salida $rc"
    prev=$(status_get .consecutive_failures); fails=$(( ${prev:-0} + 1 ))
    status_write --arg err "$err" --argjson f "$fails" \
      '.running=false | .last_result="error" | .last_error=$err | .consecutive_failures=$f'
    log "=== backup FALLÓ ($fails seguido/s): $err ==="
    # Avisa en el 1.er fallo y luego cada 6 intentos, para no inundar el chat.
    if (( fails == 1 || fails % 6 == 0 )); then
      notify "❌ Falló el backup de finanzas ($trigger, fallo $fails seguido): $err
Último backup correcto: $(status_get .last_success || true)"
    fi
  fi
  flock -u 9
  exec 9>&-
  return $rc
}

DUE_REASON=""
backup_due() {
  local last now age hour
  last=$(status_get .last_success_epoch); last=${last:-0}
  now=$(date +%s)
  if (( last == 0 )); then
    DUE_REASON="no hay registro de un backup correcto"; return 0
  fi
  age=$(( now - last ))
  if (( age >= BACKUP_MAX_AGE_HOURS * 3600 )); then
    DUE_REASON="el último backup correcto tiene $(( age / 3600 )) h"; return 0
  fi
  hour=$(( 10#$(date +%H) ))
  if (( hour >= BACKUP_HOUR )) && [[ "$(date -d "@$last" +%F)" != "$(date +%F)" ]]; then
    DUE_REASON="backup diario (desde las ${BACKUP_HOUR}:00)"; return 0
  fi
  return 1
}

# ------------------------------------------------------------------ comandos
cmd_daemon() {
  trap 'log "detenido"; [[ -n "${SLEEP_PID:-}" ]] && kill "$SLEEP_PID" 2>/dev/null; exit 0' TERM INT
  log "iniciado: diario desde las ${BACKUP_HOUR}:00, o si el último correcto tiene más de ${BACKUP_MAX_AGE_HOURS} h (revisión cada ${BACKUP_CHECK_INTERVAL_SECONDS}s)"
  mkdir -p "$STATE_DIR"
  status_write '.running=false'
  while true; do
    if backup_due; then
      log "toca backup: $DUE_REASON"
      run_backup scheduled || true
    fi
    sleep "$BACKUP_CHECK_INTERVAL_SECONDS" &
    SLEEP_PID=$!
    wait "$SLEEP_PID" || true
  done
}

cmd_init() {
  require_restic_env
  case "$(repo_state)" in
    ok)             log "el repositorio ya existe; no hay nada que hacer" ;;
    missing)        restic init
                    log "repositorio creado. Guarda RESTIC_PASSWORD en tu gestor de contraseñas AHORA: sin ella los backups no se pueden leer." ;;
    wrong_password) die "ya existe un repositorio en esa ubicación con otra contraseña" ;;
    *)              die "no se pudo acceder: $(head -n 3 "$WORK_TMP/restic-cat.err" | tr '\n' ' ')" ;;
  esac
}

cmd_status() {
  if [[ ! -s "$STATUS_FILE" ]]; then echo "Sin estado todavía (no ha corrido ningún backup)."; return 0; fi
  local last now
  jq . "$STATUS_FILE"
  last=$(status_get .last_success_epoch)
  if [[ -n "$last" ]]; then
    now=$(date +%s)
    echo "Último backup correcto hace $(( (now - last) / 3600 )) h $(( (now - last) % 3600 / 60 )) min"
  fi
}

restore_snapshot_to() {   # <snapshot> <carpeta destino>
  local snap=$1 target=$2
  if [[ "$snap" == latest ]]; then
    restic restore latest --host "$RESTIC_HOST" --target "$target"
  else
    restic restore "$snap" --target "$target"
  fi
  [[ -f "$target$SRC_ROOT/db/manifest.json" ]] || die "el snapshot no contiene db/manifest.json"
}

table_summary() {   # <base de datos>
  psql -XAtq -d "$1" -c "
    select 'tablas: ' || count(*) from information_schema.tables where table_schema='public'
    union all
    select t || ': ' || (xpath('/row/c/text()', query_to_xml('select count(*) as c from ' || t, false, true, '')))[1]::text
    from unnest(array['accounts','entries','transactions','categories','workflow_entity','credentials_entity']) t
    where to_regclass('public.' || t) is not null"
}

cmd_verify() {
  local snap=${1:-latest} base name db
  require_restic_env
  check_repo
  wait_db
  TMP_DIR=$(mktemp -d "$WORK_TMP/verify.XXXXXX")
  trap 'rm -rf "$TMP_DIR"; for d in verify_sure_$$ verify_n8n_$$; do dropdb --if-exists "$d" 2>/dev/null || true; done' EXIT
  log "restaurando $snap en una carpeta temporal…"
  restore_snapshot_to "$snap" "$TMP_DIR"
  base="$TMP_DIR$SRC_ROOT"
  echo "--- manifiesto ---"; jq . "$base/db/manifest.json"
  for name in sure n8n; do
    db="verify_${name}_$$"
    log "probando $name.dump en la base temporal $db…"
    createdb "$db"
    pg_restore --no-owner --no-acl --exit-on-error -d "$db" "$base/db/$name.dump"
    table_summary "$db" | sed "s/^/  $name · /"
    dropdb "$db"
  done
  for name in "${VOLUMES[@]}"; do
    [[ -d "$base/volumes/$name" ]] || die "falta el volumen $name en el snapshot"
    echo "  volumen $name: $(find "$base/volumes/$name" -type f | wc -l) archivos, $(du -sh "$base/volumes/$name" | cut -f1)"
  done
  for name in .env docker-compose.yml; do
    [[ -f "$base/config/$name" ]] || die "falta config/$name en el snapshot"
  done
  echo "  config: .env y docker-compose.yml presentes"
  log "VERIFICACIÓN CORRECTA: el snapshot $snap se puede restaurar"
}

cmd_restore() {
  local snap=latest yes=false arg base n answer out v
  for arg in "$@"; do
    case "$arg" in
      --yes) yes=true ;;
      -*)    die "opción desconocida: $arg" ;;
      *)     snap=$arg ;;
    esac
  done
  require_restic_env
  check_repo
  wait_db

  for v in "${VOLUMES[@]}"; do
    touch "$SRC_ROOT/volumes/$v/.restore-test" 2>/dev/null \
      || die "el volumen $v no tiene permiso de escritura (usa el servicio 'restore', no 'backup')"
    rm -f "$SRC_ROOT/volumes/$v/.restore-test"
  done

  n=$(psql -XAtq -d postgres -c "select count(*) from pg_stat_activity
        where datname in ('$SURE_DB','$N8N_DB') and pid <> pg_backend_pid()")
  if (( n > 0 )); then
    die "hay $n conexión(es) abiertas a las bases. Detén primero: docker compose stop web worker n8n backup"
  fi

  TMP_DIR=$(mktemp -d "$WORK_TMP/restore.XXXXXX")
  trap 'rm -rf "$TMP_DIR"' EXIT
  step "descargando el snapshot $snap"
  restore_snapshot_to "$snap" "$TMP_DIR"
  base="$TMP_DIR$SRC_ROOT"
  echo "--- manifiesto del backup ---"; jq . "$base/db/manifest.json"

  local b_sure b_n8n
  b_sure=$(jq -r '.sure_image_tag' "$base/db/manifest.json")
  b_n8n=$(jq -r '.n8n_image_tag' "$base/db/manifest.json")
  [[ "$b_sure" == "${SURE_IMAGE_TAG:-}" ]] || warn "el backup es de Sure $b_sure y el .env actual usa ${SURE_IMAGE_TAG:-?}. Si el actual es más viejo, fija SURE_IMAGE_TAG=$b_sure."
  [[ "$b_n8n"  == "${N8N_IMAGE_TAG:-}"  ]] || warn "el backup es de n8n $b_n8n y el .env actual usa ${N8N_IMAGE_TAG:-?}. Si el actual es más viejo, fija N8N_IMAGE_TAG=$b_n8n."

  if [[ "$yes" != true ]]; then
    echo
    echo "Esto REEMPLAZA las bases '$SURE_DB' y '$N8N_DB' y los volúmenes ${VOLUMES[*]}."
    read -r -p "Escribe RESTAURAR para continuar: " answer || die "sin terminal para confirmar (usa --yes)"
    [[ "$answer" == RESTAURAR ]] || die "cancelado"
  fi

  step "restaurando roles"
  psql -X -q -d postgres -f "$base/db/globals.sql" >/dev/null 2>"$TMP_DIR/globals.err" || true
  # Las contraseñas válidas son las del .env actual
  psql -X -q -v ON_ERROR_STOP=1 -d postgres \
       -v su="$PGUSER" -v su_pw="$PGPASSWORD" -v n8n_user="$N8N_DB_USER" -v n8n_pw="${N8N_DB_PASSWORD:?falta N8N_DB_PASSWORD}" <<'EOSQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'n8n') THEN CREATE ROLE n8n LOGIN; END IF;
END $$;
ALTER ROLE :"su" PASSWORD :'su_pw';
ALTER ROLE :"n8n_user" LOGIN PASSWORD :'n8n_pw';
EOSQL

  step "restaurando la base de Sure"
  dropdb --if-exists "$SURE_DB"
  createdb -O "$PGUSER" "$SURE_DB"
  pg_restore --exit-on-error -d "$SURE_DB" "$base/db/sure.dump"

  step "restaurando la base de n8n"
  dropdb --if-exists "$N8N_DB"
  createdb -O "$N8N_DB_USER" "$N8N_DB"
  pg_restore --exit-on-error -d "$N8N_DB" "$base/db/n8n.dump"

  psql -X -q -v ON_ERROR_STOP=1 -d postgres -v s="$SURE_DB" -v n="$N8N_DB" <<'EOSQL'
REVOKE ALL ON DATABASE :"s" FROM PUBLIC;
REVOKE ALL ON DATABASE :"n" FROM PUBLIC;
EOSQL

  for v in "${VOLUMES[@]}"; do
    step "restaurando el volumen $v"
    [[ -d "$base/volumes/$v" ]] || die "falta el volumen $v en el snapshot"
    find "$SRC_ROOT/volumes/$v" -mindepth 1 -delete
    cp -a "$base/volumes/$v/." "$SRC_ROOT/volumes/$v/"
  done

  if [[ -d "$PROJECT_DIR" ]]; then
    out="$PROJECT_DIR/restored-config/$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$out"
    cp -a "$base/config/." "$out/"
    chmod -R go-rwx "$PROJECT_DIR/restored-config"
    log "configuración del backup copiada a ./restored-config/$(basename "$out") (compara su .env con el actual)"
  fi

  log "RESTAURACIÓN TERMINADA. Ahora: docker compose up -d"
}

usage() { awk 'NR>2 && /^#/ {sub(/^# ?/,""); print; next} NR>2 {exit}' "$0"; }

main() {
  local cmd=${1:-daemon}
  [[ $# -gt 0 ]] && shift
  case "$cmd" in
    daemon)      cmd_daemon ;;
    init)        cmd_init ;;
    now)         run_backup manual ;;
    status)      cmd_status ;;
    snapshots)   require_restic_env; restic snapshots "$@" ;;
    check)       require_restic_env; restic check "$@" ;;
    verify)      cmd_verify "$@" ;;
    restore)     cmd_restore "$@" ;;
    test-notify) notify "🔔 Prueba de avisos de backup de finanzas ($(iso_now))" ;;
    restic)      require_restic_env; restic "$@" ;;
    help|-h|--help) usage ;;
    *)           usage; die "comando desconocido: $cmd" ;;
  esac
}

main "$@"
