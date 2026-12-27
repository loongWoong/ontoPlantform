#!/usr/bin/env bash
# Deploy the current workspace to the NAS and start Docker Compose.
# Usage: scripts/deploy_nas.sh [--remote-root onto-platform] [--skip-sync]
# Environment: NAS_HOST=user@nas.example.invalid  ONTO_HOST_PORT=8080
#              ONTO_API_TOKEN=<required for LAN bind>  PYTHON_IMAGE=<mirror base>
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "$0")/.." && pwd)"
NAS_HOST="${NAS_HOST:-}"
if [ -z "$NAS_HOST" ]; then
  echo 'NAS_HOST is required, e.g. NAS_HOST=user@nas.example.invalid ./scripts/deploy_nas.sh' >&2
  exit 2
fi
PROJECT_NAME="${PROJECT_NAME:-onto-platform}"
REMOTE_ROOT="${REMOTE_ROOT:-~/${PROJECT_NAME}}"
REMOTE_ROOT="${REMOTE_ROOT#\~/}"
if [[ "$REMOTE_ROOT" != /* ]]; then
  REMOTE_ROOT="$HOME/$REMOTE_ROOT"
fi
SKIP_SYNC=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --skip-sync) SKIP_SYNC=1; shift ;;
    --remote-root) REMOTE_ROOT="${2:?missing remote root}"; shift 2 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

# Load deployment values from gitignored local .env when present.
if [ -f "$ROOT_DIR/.env" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ROOT_DIR/.env"
  set +a
fi
REMOTE_Q="$(printf '%q' "$REMOTE_ROOT")"
REMOTE_CMD="cd $REMOTE_Q && git fetch --all --prune && git pull --ff-only"
if [ "$SKIP_SYNC" -eq 0 ]; then
  echo "[deploy] syncing $ROOT_DIR -> $NAS_HOST:$REMOTE_ROOT"
  # scp is reliable when the NAS cannot reach GitHub; exclude local state and
  # secrets.  The archive also includes tracked files not yet committed.
  mkdir -p "$ROOT_DIR/.tmp"
  TAR="$ROOT_DIR/.tmp/ontoplatform-deploy.tar.gz"
  trap 'rm -f "$TAR"' EXIT
  COPYFILE_DISABLE=1 tar -C "$ROOT_DIR" \
    --exclude='.git' --exclude='.onto' --exclude='.pytest_cache' \
    --exclude='__pycache__' --exclude='.venv' --exclude='frontend/node_modules' \
    --exclude='.tmp' --exclude='.env' --exclude='*.db' --exclude='.DS_Store' \
    -czf "$TAR" .
  scp -q "$TAR" "$NAS_HOST:/tmp/ontoplatform-deploy.tar.gz"
  ssh -o BatchMode=yes "$NAS_HOST" "mkdir -p $REMOTE_Q && tar -xzf /tmp/ontoplatform-deploy.tar.gz -C $REMOTE_Q && rm -f /tmp/ontoplatform-deploy.tar.gz"
fi
if [ "${ONTO_BUILD_FRONTEND:-0}" = "1" ]; then
  echo "[deploy] building React console before Docker image"
  command -v npm >/dev/null 2>&1 || { echo 'npm is required for ONTO_BUILD_FRONTEND=1' >&2; exit 1; }
  npm --prefix "$ROOT_DIR/frontend" run build
  mkdir -p "$ROOT_DIR/.tmp"
  WRAP_TAR="$ROOT_DIR/.tmp/ontoplatform-ui.tar.gz"
  trap 'rm -f "${TAR:-}" "$WRAP_TAR"' EXIT
  COPYFILE_DISABLE=1 tar -C "$ROOT_DIR/src/onto_platform/interfaces/web/dist" \
    --exclude='.DS_Store' -czf "$WRAP_TAR" .
  scp -q "$WRAP_TAR" "$NAS_HOST:/tmp/ontoplatform-web-dist.tar.gz"
  ssh -o BatchMode=yes "$NAS_HOST" "rm -rf $REMOTE_Q/src/onto_platform/interfaces/web/dist && mkdir -p $REMOTE_Q/src/onto_platform/interfaces/web/dist && tar -xzf /tmp/ontoplatform-web-dist.tar.gz -C $REMOTE_Q/src/onto_platform/interfaces/web/dist && rm -f /tmp/ontoplatform-web-dist.tar.gz"
fi
# Never overwrite a remote secret with an empty file. If local .env exists,
# install it atomically; otherwise require the remote checkout's .env.
if [ -f "$ROOT_DIR/.env" ]; then
  ssh -o BatchMode=yes "$NAS_HOST" "mkdir -p $REMOTE_Q && chmod 700 $REMOTE_Q"
  scp -q "$ROOT_DIR/.env" "$NAS_HOST:$REMOTE_Q/.env"
  ssh -o BatchMode=yes "$NAS_HOST" "chmod 600 $REMOTE_Q/.env"
else
  ssh -o BatchMode=yes "$NAS_HOST" "test -f $REMOTE_Q/.env || { echo '[deploy] missing ONTO_API_TOKEN config: create local .env or remote .env' >&2; exit 1; }"
fi
# Try git pull when the remote is a Git checkout; for an extracted scp tree
# there is nothing to pull, but the deployed files are already synced.
if [ "$SKIP_SYNC" -eq 1 ]; then
  ssh -o BatchMode=yes "$NAS_HOST" "if [ -d $REMOTE_Q/.git ]; then $REMOTE_CMD; else echo '[deploy] remote checkout is not a git repository; using existing files'; fi"
else
  ssh -o BatchMode=yes "$NAS_HOST" "if [ -d $REMOTE_Q/.git ]; then $REMOTE_CMD; else echo '[deploy] remote checkout is not a git repository; using synced files'; fi"
fi
PORT="${ONTO_HOST_PORT:-8080}"
PYTHON_IMAGE="${PYTHON_IMAGE:-docker.1panel.live/library/python:3.12-slim}"
ssh -o BatchMode=yes "$NAS_HOST" "cd $REMOTE_Q && COMPOSE_PROJECT_NAME=$PROJECT_NAME CONTAINER_NAME=$PROJECT_NAME HOST_PORT=$PORT PROJECT_NAME=$PROJECT_NAME PYTHON_IMAGE=$PYTHON_IMAGE docker compose -p $PROJECT_NAME up -d --build"
ssh -o BatchMode=yes "$NAS_HOST" "for i in \$(seq 1 30); do curl -fsS --max-time 5 http://127.0.0.1:$PORT/api/health >/dev/null && { echo '[deploy] healthy: harness host:$PORT'; exit 0; }; sleep 1; done; docker logs --tail=40 ontoplatform >&2; exit 1"
