#!/usr/bin/env bash
# Generic project-preserving Docker NAS deployment.
# Usage: deploy-nas.sh PROJECT_ROOT NAS_HOST [REMOTE_NAME]
set -euo pipefail
ROOT="${1:?"usage: deploy-nas.sh PROJECT_ROOT NAS_HOST [REMOTE_NAME]"}"
NAS="${2:?usage: deploy-nas.sh PROJECT_ROOT NAS_HOST [REMOTE_NAME]}"
[ -d "$ROOT" ] || { echo "project root not found: $ROOT" >&2; exit 2; }
ROOT="$(cd "$ROOT" && pwd)"
if [ -f "$ROOT/.env" ]; then set -a; . "$ROOT/.env"; set +a; fi
HOST_PORT="${HOST_PORT:-${ONTO_HOST_PORT:-8080}}"
RAW_NAME="${3:-${PROJECT_NAME:-}}"
if [ -z "$RAW_NAME" ]; then
  RAW_NAME="$(basename "$ROOT")"
  if [ -f "$ROOT/pyproject.toml" ]; then
    n="$(sed -n 's/^name[[:space:]]*=[[:space:]]*["'\'' ]*\([^"'\''[:space:]]*\).*/\1/p' "$ROOT/pyproject.toml" | head -1)"
    [ -n "$n" ] && RAW_NAME="$n"
  fi
fi
NAME="$(printf '%s' "$RAW_NAME" | tr '[:upper:]_' '[:lower:]-' | tr -cd 'a-z0-9.-' | sed -E 's/^[.-]+|[.-]+$//g')"
[ -n "$NAME" ] || { echo 'cannot derive safe project name' >&2; exit 2; }
REMOTE_NAME="${REMOTE_NAME:-$NAME}"
case "$REMOTE_NAME" in *[!A-Za-z0-9._-]*|*..*|.*) echo "unsafe remote name: $REMOTE_NAME" >&2; exit 2;; esac
REMOTE="${REMOTE_ROOT:-$REMOTE_NAME}"
REMOTE="${REMOTE//\~/$HOME}"
if [[ "$REMOTE" != /* ]]; then REMOTE="~/$REMOTE"; fi
CONTAINER_NAME="${CONTAINER_NAME:-$NAME}"
CONTAINER_PORT="${CONTAINER_PORT:-${ONTO_CONTAINER_PORT:-8100}}"
HEALTH_PATH="${HEALTH_PATH:-/api/health}"
SSH=(ssh -o BatchMode=yes)
# Strict same-project port check; abort on unknown listener (never kill it).
PORT_CHECK="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/check-port.sh"
if ! "$PORT_CHECK" "$NAS" "$HOST_PORT" "$NAME"; then
  echo "[deploy] refusing to replace non-matching owner on port $HOST_PORT; choose a free port with HOST_PORT=<port>." >&2
  exit 3
fi
echo "[deploy] project=$NAME container=$CONTAINER_NAME remote=$REMOTE port=$HOST_PORT"
TMPDIR_LOCAL="$ROOT/.tmp"; mkdir -p "$TMPDIR_LOCAL"
TAR="$TMPDIR_LOCAL/${NAME}-deploy.tar.gz"
trap 'rm -f "$TAR"' EXIT
COPYFILE_DISABLE=1 tar -C "$ROOT" --exclude='.git' --exclude='.onto' --exclude='.pytest_cache' \
  --exclude='__pycache__' --exclude='.venv' --exclude='frontend/node_modules' --exclude='node_modules' \
  --exclude='.tmp' --exclude='.env' --exclude='*.db' --exclude='.DS_Store' -czf "$TAR" .
REMOTE_Q="\"\$HOME/${REMOTE//\~\//}\""
"${SSH[@]}" "$NAS" "mkdir -p $REMOTE_Q && chmod 700 $REMOTE_Q"
scp -q "$TAR" "$NAS:/tmp/${NAME}-deploy.tar.gz"
"${SSH[@]}" "$NAS" "tar -xzf /tmp/${NAME}-deploy.tar.gz -C $REMOTE_Q && rm -f /tmp/${NAME}-deploy.tar.gz"
if [ -f "$ROOT/.env" ]; then
  scp -q "$ROOT/.env" "$NAS:$REMOTE/.env"
  "${SSH[@]}" "$NAS" "chmod 600 $REMOTE_Q/.env"
else
  "${SSH[@]}" "$NAS" "test -f $REMOTE_Q/.env || { echo '[deploy] missing .env; refusing to start without secret configuration' >&2; exit 1; }"
fi
# Pass project identity and chosen port explicitly so old template defaults are not inherited.
"${SSH[@]}" "$NAS" "cd $REMOTE_Q && COMPOSE_PROJECT_NAME=$NAME CONTAINER_NAME=${CONTAINER_NAME:-$NAME} HOST_PORT=$HOST_PORT CONTAINER_PORT=$CONTAINER_PORT PROJECT_NAME=$NAME PYTHON_IMAGE=$PYTHON_IMAGE docker compose -p $NAME up -d --build"
"${SSH[@]}" "$NAS" "cd $REMOTE_Q && COMPOSE_PROJECT_NAME=$NAME docker compose -p $NAME ps"
"${SSH[@]}" "$NAS" <<'REMOTE'
for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do
  curl -fsS --max-time 5 "http://127.0.0.1:$HOST_PORT$HEALTH_PATH" >/dev/null && { echo '[deploy] healthy'; exit 0; }
  sleep 1
done
docker logs --tail 40 $NAME >&2
exit 1
REMOTE
