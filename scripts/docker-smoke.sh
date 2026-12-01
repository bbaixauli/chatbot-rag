#!/usr/bin/env bash
# Prueba de humo del despliegue con Docker: construye las imágenes, arranca el compose con
# modelos simulados y comprueba el recorrido principal a través de nginx.
# Uso: scripts/docker-smoke.sh   (desde la raíz del repositorio)
set -euo pipefail

cd "$(dirname "$0")/.."
PROJECT=chatbot-rag-smoke
PORT=${SMOKE_PORT:-18080}
BASE="http://127.0.0.1:${PORT}"
WORK=$(mktemp -d)
# Ruta de WORK para Docker: en Git Bash (Windows) debe tener formato de Windows.
WORK_HOST=$(cd "$WORK" && (pwd -W 2>/dev/null || pwd))
ENV_FILE="$WORK_HOST/smoke.env"
COOKIES="$WORK/cookies.txt"

cat > "$ENV_FILE" <<ENV
CHATBOT_LLM_PROVIDER=fake
CHATBOT_EMBEDDING_PROVIDER=fake
CHATBOT_ADMIN_PASSWORD=smoke-secreto
CHATBOT_SESSION_SECRET=smoke-session-secret
CHATBOT_RATE_LIMIT_LOGIN_PER_MINUTE=3
ENV

export CHATBOT_ENV_FILE="$ENV_FILE" CHATBOT_HTTP_PORT="$PORT" CHATBOT_HTTP_BIND=127.0.0.1
compose() { docker compose -p "$PROJECT" "$@"; }

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "--- Logs de los contenedores ---"
    compose logs --no-color --tail 80 || true
  fi
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$WORK"
  exit "$status"
}
trap cleanup EXIT

fail() { echo "ERROR: $*" >&2; exit 1; }
step() { echo "==> $*"; }

step "Construyendo y arrancando"
compose up -d --build --wait --wait-timeout 180

step "La SPA se sirve y las rutas del cliente devuelven index.html"
curl -fsS "$BASE/" | grep -q '<div id="root">' || fail "index.html no servido"
curl -fsS "$BASE/admin/documents" | grep -q '<div id="root">' || fail "sin fallback de la SPA"

step "La API responde a través de nginx con id de petición"
headers=$(curl -fsS -D - -o "$WORK/health.json" "$BASE/api/v1/health")
grep -q '"status":"ok"' "$WORK/health.json" || fail "health no ok: $(cat "$WORK/health.json")"
echo "$headers" | grep -qi '^x-request-id:' || fail "falta X-Request-ID"

step "La apariencia configurable se sirve a través de nginx"
curl -fsS "$BASE/" | grep -q '/api/v1/appearance.css' || fail "index.html no enlaza la apariencia"
curl -fsS -D "$WORK/appearance.headers" "$BASE/api/v1/appearance.css" | grep -q -- '--color-marca:'   || fail "no se sirve la hoja de apariencia"
grep -qi '^content-type: text/css' "$WORK/appearance.headers" || fail "tipo de la hoja de apariencia"

step "El chat responde en streaming"
curl -fsS -N -H 'Content-Type: application/json' -d '{"message":"Hola desde Docker"}' \
  "$BASE/api/v1/chat" > "$WORK/chat.txt"
grep -q 'event: done' "$WORK/chat.txt" || fail "el chat no terminó: $(cat "$WORK/chat.txt")"
grep -q 'Hola desde Docker' "$WORK/chat.txt" || fail "respuesta inesperada"

step "Administración: inicio de sesión y subida de un documento"
curl -fsS -c "$COOKIES" -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"smoke-secreto"}' "$BASE/api/v1/admin/session" >/dev/null
printf '# Vacaciones\n\nCada persona dispone de 23 días laborables de vacaciones al año.\n' \
  > "$WORK/vacaciones.md"
curl -fsS -b "$COOKIES" -F "files=@$WORK/vacaciones.md" "$BASE/api/v1/admin/documents" >/dev/null
for _ in $(seq 1 30); do
  curl -fsS -b "$COOKIES" "$BASE/api/v1/admin/documents" | grep -q '"status":"ready"' && break
  sleep 1
done
curl -fsS -b "$COOKIES" "$BASE/api/v1/admin/documents" | grep -q '"status":"ready"' \
  || fail "el documento no se indexó"

step "Límite de intentos de inicio de sesión"
codes=""
for _ in 1 2 3 4; do
  codes+=$(curl -s -o /dev/null -w '%{http_code} ' -H 'Content-Type: application/json' \
    -d '{"username":"admin","password":"mala"}' "$BASE/api/v1/admin/session")
done
echo "    códigos: $codes"
[[ "$codes" == *429* ]] || fail "no se aplicó el límite de peticiones"

step "Sesiones privadas: cada visitante ve solo sus conversaciones"
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
private_sessions() {  # private_sessions <true|false>
  code -b "$COOKIES" -X PUT -H 'Content-Type: application/json' \
    -d "{\"private_sessions\":$1}" "$BASE/api/v1/admin/access"
}
start_session() { code -c "$WORK/$1" -b "$WORK/$1" -X POST "$BASE/api/v1/auth/anonymous"; }
[ "$(start_session p0)" = 403 ] || fail "sesión privada sin activarlas"
[ "$(private_sessions true)" = 200 ] || fail "no se pudieron activar las sesiones privadas"
[ "$(code "$BASE/api/v1/conversations")" = 401 ] || fail "historial compartido con sesiones privadas"
# Tienen su propio límite: el de inicios de sesión ya está agotado en este punto.
[ "$(start_session p1)" = 200 ] || fail "primera sesión privada rechazada"
[ "$(start_session p2)" = 200 ] || fail "segunda sesión privada rechazada"
curl -fsS -b "$WORK/p1" -H 'Content-Type: application/json' -d '{"message":"Pregunta privada"}' \
  "$BASE/api/v1/chat" > "$WORK/private-chat.txt"
curl -fsS -b "$WORK/p1" "$BASE/api/v1/conversations" | grep -q 'Pregunta privada' \
  || fail "la sesión privada no ve su conversación"
[ "$(curl -fsS -b "$WORK/p2" "$BASE/api/v1/conversations")" = "[]" ] \
  || fail "una sesión privada ve conversaciones de otra"
[ "$(start_session p1)" = 200 ] || fail "no se pudo terminar la sesión privada"
[ "$(curl -fsS -b "$WORK/p1" "$BASE/api/v1/conversations")" = "[]" ] \
  || fail "una sesión nueva ve conversaciones anteriores"

step "Widget para otras webs (#31): script, CORS y chat desde otro origen"
WEB=https://web.example
curl -fsS -D "$WORK/widget.headers" -o "$WORK/chatbot.js" "$BASE/widget/chatbot.js" \
  || fail "no se sirve /widget/chatbot.js"
grep -qi '^content-type: .*javascript' "$WORK/widget.headers" || fail "tipo del script del widget"
grep -qi '^cross-origin-resource-policy: cross-origin' "$WORK/widget.headers" \
  || fail "falta Cross-Origin-Resource-Policy en el script del widget"
grep -qi '^cache-control: no-cache' "$WORK/widget.headers" || fail "el script del widget se cachea"
[ "$(code -b "$COOKIES" -X PUT -H 'Content-Type: application/json' \
  -d "{\"enabled\":true,\"allowed_origins\":[\"$WEB\"]}" "$BASE/api/v1/admin/widget")" = 200 ] \
  || fail "no se pudo activar el widget"
curl -fsS -D - -o /dev/null -X OPTIONS -H "Origin: $WEB" \
  -H 'Access-Control-Request-Method: POST' -H 'Access-Control-Request-Headers: authorization' \
  "$BASE/api/v1/widget/chat" | grep -qi "^access-control-allow-origin: $WEB" \
  || fail "el proxy no deja pasar el CORS del widget"
token=$(curl -fsS -X POST -H "Origin: $WEB" "$BASE/api/v1/widget/session" \
  | sed -n 's/.*"token":"\([^"]*\)".*/\1/p')
[ -n "$token" ] || fail "el widget no obtuvo un token"
curl -fsS -N -H "Origin: $WEB" -H "Authorization: Bearer $token" \
  -H 'Content-Type: application/json' -d '{"message":"Hola desde el widget"}' \
  "$BASE/api/v1/widget/chat" > "$WORK/widget-chat.txt"
grep -q 'event: done' "$WORK/widget-chat.txt" || fail "el chat del widget no terminó"
[ "$(code -X POST -H 'Origin: https://otra.example' "$BASE/api/v1/widget/session")" = 403 ] \
  || fail "el widget responde a un origen no permitido"
[ "$(code -b "$COOKIES" -X PUT -H 'Content-Type: application/json' \
  -d '{"enabled":false}' "$BASE/api/v1/admin/widget")" = 200 ] \
  || fail "no se pudo desactivar el widget"

[ "$(private_sessions false)" = 200 ] || fail "no se pudieron desactivar las sesiones privadas"
curl -fsS "$BASE/api/v1/conversations" | grep -q 'Hola desde Docker' \
  || fail "no se volvió al historial compartido"
curl -fsS "$BASE/api/v1/conversations" | grep -q 'Pregunta privada' \
  && fail "una conversación privada aparece en el historial compartido"

step "Copia de seguridad"
# Las salidas se guardan antes de comprobarlas: con `grep -q` en una tubería, compose puede
# recibir SIGPIPE y `pipefail` daría el paso por fallido.
created=$(compose exec -T backend python -m app.backup create --keep 3)
echo "$created" | grep -q 'Copia creada' || fail "no se creó la copia: $created"

step "Los datos persisten tras recrear el backend"
compose up -d --force-recreate --wait --wait-timeout 120 backend
curl -fsS "$BASE/api/v1/conversations" | grep -q 'Hola desde Docker' || fail "se perdieron los datos"
compose exec -T backend sh -c 'ls /data/backups/*.tar.gz' >/dev/null || fail "se perdió la copia"

step "Restauración de la copia (procedimiento de docs/despliegue.md)"
mkdir -p "$WORK/backups"
compose cp backend:/data/backups/. "$WORK/backups" >/dev/null
archive=$(cd "$WORK/backups" && ls chatbot-backup-*.tar.gz | head -1)
# Cambio posterior a la copia: debe desaparecer al restaurar.
curl -fsS -H 'Content-Type: application/json' -d '{"message":"Posterior a la copia"}' \
  "$BASE/api/v1/chat" >/dev/null
compose stop backend >/dev/null
restored=$(MSYS_NO_PATHCONV=1 compose run --rm -T -v "$WORK_HOST/backups:/restaurar:ro" \
  --entrypoint python backend -m app.backup restore "/restaurar/$archive" --force)
echo "$restored" | grep -q 'Copia restaurada' || fail "no se restauró la copia: $restored"
compose up -d --wait --wait-timeout 120 backend
curl -fsS "$BASE/api/v1/conversations" > "$WORK/conversations.json"
grep -q 'Hola desde Docker' "$WORK/conversations.json" || fail "faltan datos restaurados"
grep -q 'Posterior a la copia' "$WORK/conversations.json" && fail "no se restauró el estado de la copia"
curl -fsS -c "$COOKIES" -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"smoke-secreto"}' "$BASE/api/v1/admin/session" >/dev/null \
  || fail "no se pudo iniciar sesión tras restaurar"
for _ in $(seq 1 30); do
  curl -fsS -b "$COOKIES" "$BASE/api/v1/admin/documents" | grep -q '"status":"ready"' && break
  sleep 1
done
curl -fsS -b "$COOKIES" "$BASE/api/v1/admin/documents/stats" | grep -q '"chunks":[1-9]' \
  || fail "el índice no se reconstruyó: $(curl -fsS -b "$COOKIES" "$BASE/api/v1/admin/documents/stats")"

step "Logs en JSON"
# Sin `grep -q` tras `compose logs`: con pipefail, si grep sale al encontrarlo, compose
# recibe SIGPIPE y la tubería falla aunque el texto esté (fallo intermitente con logs largos).
compose logs --no-color backend | grep '"logger": "app.access"' >/dev/null || fail "logs sin formato JSON"

echo "Prueba de humo superada."
