#!/usr/bin/env bash
# Revisa lo que está preparado para commit (git add) ANTES de subirlo a GitHub.
# No imprime ningún secreto: solo el nombre de la variable o el archivo.
#
# Uso (desde ~/finanzas, después de "git add ."):
#     bash scripts/revisar-antes-de-subir.sh
#
# Termina con código 1 si encuentra algo que no debe subirse.
set -uo pipefail

cd "$(dirname "$0")/.." || exit 1
git rev-parse --git-dir >/dev/null 2>&1 || { echo "Esto no es un repositorio git (falta git init)." >&2; exit 1; }

problemas=0
mal()   { echo "  ❌ $*"; problemas=$((problemas + 1)); }
aviso() { echo "  ⚠️  $*"; }

mapfile -t archivos < <(git diff --cached --name-only --diff-filter=ACMR)
if [ "${#archivos[@]}" -eq 0 ]; then
  echo "No hay nada preparado. Ejecuta primero: git add ." >&2
  exit 1
fi
echo "Archivos preparados para el commit: ${#archivos[@]}"

# 1. Nombres de archivo que nunca deben subirse ---------------------------
echo "1) Nombres de archivo prohibidos"
for f in "${archivos[@]}"; do
  base=${f##*/}
  case "$base" in
    .env.example|requirements.txt) continue ;;
  esac
  case "$f" in
    .env|.env.*|*/.env|*/.env.*) mal "$f (archivo .env)" ;;
    estados*/*|*/estados*/*)     mal "$f (carpeta de estados)" ;;
    restored-config/*|secretos/*) mal "$f (configuración restaurada o secretos)" ;;
    *Zone.Identifier)            mal "$f (basura de Windows)" ;;
    *.pdf|*.PDF|*.csv|*.CSV|*.xls|*.XLS|*.xlsx|*.XLSX|*.ofx|*.qif|*.txt|*.zip|*.key|*.pem)
                                 mal "$f (posible archivo bancario o clave)" ;;
  esac
done

# 2. Tamaño (un archivo grande suele ser un estado o un volcado) ---------
echo "2) Archivos de más de 500 KB"
for f in "${archivos[@]}"; do
  tam=$(git cat-file -s ":$f" 2>/dev/null || echo 0)
  [ "$tam" -gt 512000 ] && mal "$f ($((tam / 1024)) KB)"
done

# 3. Valores reales del .env dentro de los archivos ----------------------
echo "3) Valores secretos del .env copiados en algún archivo"
buscar_valor() {  # $1 = nombre (para el mensaje), $2 = valor (no se imprime)
  local donde
  [ "${#2}" -lt 8 ] && return 0
  donde=$(git grep --cached -l -F -e "$2" -- . 2>/dev/null | tr '\n' ' ')
  [ -n "$donde" ] && mal "el valor de $1 aparece en: $donde"
}
if [ -f .env ]; then
  while IFS= read -r linea || [ -n "$linea" ]; do
    case "$linea" in ''|'#'*) continue ;; esac
    clave=${linea%%=*}
    valor=${linea#*=}
    valor=${valor#\'}; valor=${valor%\'}; valor=${valor#\"}; valor=${valor%\"}
    [ -z "$valor" ] && continue
    case "$clave" in
      *PASSWORD*|*SECRET*|*TOKEN*|*_KEY|*_KEY_*|*ENCRYPTION*|*SALT*|AWS_ACCESS_KEY_ID|SURE_API_KEY)
        if [[ "$valor" == *'{'* ]]; then
          # JSON del token de Google: revisa cada token por separado
          while IFS= read -r t; do buscar_valor "$clave (${t%%=*})" "${t#*=}"; done < <(
            printf '%s' "$valor" | grep -oE '"(access|refresh)_token" *: *"[^"]+"' |
              sed -E 's/"([a-z_]+)" *: *"([^"]+)"/\1=\2/')
        else
          buscar_valor "$clave" "$valor"
        fi ;;
    esac
  done < .env
else
  aviso "no hay .env en esta carpeta; se omite esta comprobación"
fi

# 4. Patrones de credenciales conocidas ----------------------------------
echo "4) Patrones de credenciales (Telegram, Google, Sure, claves privadas)"
patron='[0-9]{8,10}:AA[A-Za-z0-9_-]{30,}|ya29\.[A-Za-z0-9_-]{20,}|"refresh_token" *: *"1//|GOCSPX-[A-Za-z0-9_-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{20,}'
hallados=$(git grep --cached -l -E -e "$patron" -- . 2>/dev/null | tr '\n' ' ')
[ -n "$hallados" ] && mal "posible credencial en: $hallados"

# 5. Correo del autor de los commits --------------------------------------
echo "5) Correo de autor"
correo=$(git config user.email || true)
if [ -z "$correo" ]; then
  mal "git no tiene user.email configurado"
elif [[ "$correo" != *@users.noreply.github.com ]]; then
  aviso "los commits llevarán el correo $correo (visible para quien vea el repo)"
fi

echo
if [ "$problemas" -gt 0 ]; then
  echo "❌ $problemas problema(s). NO hagas commit. Quita lo marcado con:"
  echo "     git rm --cached <archivo>      (y añádelo al .gitignore si hace falta)"
  exit 1
fi
echo "✅ Nada sospechoso en lo preparado. Puedes hacer el commit."
