#!/usr/bin/env bash
# Prueba de los originales en S3 (RustFS): migración desde el disco, uso, copia de seguridad y
# restauración, y vuelta al disco.
# Uso: scripts/s3-smoke.sh   (desde la raíz del repositorio)
set -euo pipefail

cd "$(dirname "$0")/.."
PROJECT=chatbot-rag-s3
PORT=${SMOKE_PORT:-18140}
BASE="http://127.0.0.1:${PORT}"
WORK=$(mktemp -d)
WORK_HOST=$(cd "$WORK" && (pwd -W 2>/dev/null || pwd))
COOKIES="$WORK/cookies.txt"

# La configuración de S3 va en el fichero de entorno; las claves, también en el entorno del
# compose (las usa RustFS).
export CHATBOT_S3_ACCESS_KEY=smoke-acceso CHATBOT_S3_SECRET_KEY=smoke-secreto-s3
env_file() {  # env_file <local|s3>
  cat > "$WORK/s3.env" <<ENV
CHATBOT_LLM_PROVIDER=fake
CHATBOT_EMBEDDING_PROVIDER=fake
CHATBOT_ADMIN_PASSWORD=s3-secreto
CHATBOT_SESSION_SECRET=s3-session-secret-de-prueba
CHATBOT_RATE_LIMIT_LOGIN_PER_MINUTE=0
CHATBOT_FILE_STORE=$1
CHATBOT_S3_ENDPOINT_URL=http://rustfs:9000
CHATBOT_S3_BUCKET=chatbot-smoke
CHATBOT_S3_ACCESS_KEY=$CHATBOT_S3_ACCESS_KEY
CHATBOT_S3_SECRET_KEY=$CHATBOT_S3_SECRET_KEY
ENV
}
env_file local

export CHATBOT_ENV_FILE="$WORK_HOST/s3.env" CHATBOT_HTTP_PORT="$PORT" CHATBOT_HTTP_BIND=127.0.0.1
compose() {
  docker compose -p "$PROJECT" -f docker-compose.yml -f docker-compose.s3.yml "$@"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "--- Logs ---"
    compose logs --no-color --tail 40 backend rustfs || true
  fi
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$WORK"
  exit "$status"
}
trap cleanup EXIT

fail() { echo "ERROR: $*" >&2; exit 1; }
step() { echo "==> $*"; }
admin() { curl -fsS -b "$COOKIES" "$@"; }
login() {
  curl -fsS -c "$COOKIES" -H 'Content-Type: application/json' \
    -d '{"username":"admin","password":"s3-secreto"}' "$BASE/api/v1/admin/session" >/dev/null
}
stats() { admin "$BASE/api/v1/admin/documents/stats"; }
wait_ready() {  # wait_ready <documentos>
  for _ in $(seq 1 60); do
    stats | grep -q "\"ready\":$1" && return 0
    sleep 1
  done
  fail "los documentos no se indexaron: $(stats)"
}
document_id() {  # document_id <fichero>
  admin "$BASE/api/v1/admin/documents" | tr '{' '\n' | grep "\"filename\":\"$1\"" \
    | sed -n 's/.*"id":"\([^"]*\)".*/\1/p'
}
storage() { compose exec -T backend python -m app.storage "$@"; }

step "Arrancando API, nginx y RustFS, con los originales todavía en disco"
compose up -d --build --wait --wait-timeout 300
login
for tema in vacaciones gastos; do
  printf '# Política de %s\n\nNormas de %s para toda la plantilla.\n' "$tema" "$tema" > "$WORK/$tema.md"
done
admin -F "files=@$WORK/vacaciones.md" -F "files=@$WORK/gastos.md" \
  "$BASE/api/v1/admin/documents" >/dev/null
wait_ready 2

step "Migración de los originales a S3 (dos veces: la segunda no copia nada)"
migrated=$(storage migrate --to s3 || true)
echo "$migrated" | grep -q 'Copiados 2 originales' || fail "migración inesperada: $migrated"
migrated=$(storage migrate --to s3 || true)
echo "$migrated" | grep -q '2 ya estaban en el destino' || fail "no se reanudó: $migrated"

step "Con CHATBOT_FILE_STORE=s3, sin los originales en disco"
env_file s3
compose up -d --wait --wait-timeout 180 --force-recreate backend
MSYS_NO_PATHCONV=1 compose exec -T backend sh -c 'rm -f /data/uploads/*.md'
login
vacaciones=$(document_id vacaciones.md)
[ -n "$vacaciones" ] || fail "no se encontró el documento"
curl -fsS "$BASE/api/v1/documents/$vacaciones/file" -b "$COOKIES" > "$WORK/descargado.md"
cmp -s "$WORK/descargado.md" "$WORK/vacaciones.md" || fail "el original servido desde S3 no coincide"
status=$(curl -s -o "$WORK/parte.md" -w '%{http_code}' -H 'Range: bytes=0-9' -b "$COOKIES" \
  "$BASE/api/v1/documents/$vacaciones/file")
[ "$status" = 206 ] || fail "Range no devolvió 206: $status"
[ "$(cat "$WORK/parte.md")" = "# Polític" ] || fail "rango inesperado: $(cat "$WORK/parte.md")"

step "Subir, reindexar y consultar con los originales en S3"
printf '# Política de teletrabajo\n\nNormas de teletrabajo para toda la plantilla.\n' \
  > "$WORK/teletrabajo.md"
admin -F "files=@$WORK/teletrabajo.md" "$BASE/api/v1/admin/documents" >/dev/null
wait_ready 3
admin -X POST "$BASE/api/v1/admin/documents/reindex" | grep -q '"scheduled":3' \
  || fail "no se programó la reindexación"
wait_ready 3
stats | grep -q '"error"' && fail "documentos con error tras reindexar: $(stats)"
curl -fsS -N -H 'Content-Type: application/json' \
  -d '{"message":"normas de teletrabajo para la plantilla"}' "$BASE/api/v1/chat" > "$WORK/chat.txt"
grep -q 'teletrabajo.md' "$WORK/chat.txt" || fail "sin fuentes: $(cat "$WORK/chat.txt")"
checked=$(storage check || true)
echo "$checked" | grep -q 'en orden' || fail "el almacenamiento no está en orden: $checked"

step "Copia de seguridad con los originales de S3 y restauración"
created=$(compose exec -T backend python -m app.backup create)
echo "$created" | grep -q 'Copia creada' || fail "no se creó la copia: $created"
mkdir -p "$WORK/backups"
compose cp backend:/data/backups/. "$WORK/backups" >/dev/null
archive=$(cd "$WORK/backups" && ls chatbot-backup-*.tar.gz | head -1)
[ "$(tar tzf "$WORK/backups/$archive" | grep -c '^uploads/.*\.md$')" -eq 3 ] \
  || fail "la copia no tiene los 3 originales: $(tar tzf "$WORK/backups/$archive")"
gastos=$(document_id gastos.md)
admin -X DELETE "$BASE/api/v1/admin/documents/$gastos" >/dev/null
compose stop backend >/dev/null 2>&1
restored=$(MSYS_NO_PATHCONV=1 compose run --rm -T --no-deps -v "$WORK_HOST/backups:/restaurar:ro" \
  --entrypoint python backend -m app.backup restore "/restaurar/$archive" --force)
echo "$restored" | grep -q '3 documentos se reindexarán' || fail "restauración inesperada: $restored"
compose up -d --wait --wait-timeout 180 backend
login
wait_ready 3
checked=$(storage check || true)
echo "$checked" | grep -q 'en orden' || fail "el bucket no quedó como la copia: $checked"

step "Vuelta de los originales al disco"
migrated=$(storage migrate --to local || true)
echo "$migrated" | grep -q 'Copiados 3 originales' || fail "migración inesperada: $migrated"
[ "$(compose exec -T backend sh -c 'ls /data/uploads/*.md | wc -l')" -eq 3 ] \
  || fail "no están los 3 originales en disco"

echo "Prueba de S3 superada."
