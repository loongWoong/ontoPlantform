#!/usr/bin/env bash
# Static checks for a project-ready Docker deployment; exits non-zero on error.
set -euo pipefail
ROOT="${1:?project root required}"; ROOT="$(cd "$ROOT" && pwd)"
[ -f "$ROOT/Dockerfile" ] || { echo 'missing Dockerfile' >&2; exit 1; }
[ -f "$ROOT/docker-compose.yml" ] || { echo 'missing docker-compose.yml' >&2; exit 1; }
[ "$(basename "$ROOT")" != "myproject" ] || { echo 'project name must not remain myproject' >&2; exit 1; }
COMPOSE="$(command -v docker >/dev/null 2>&1 && echo ok || true)"
[ -n "$COMPOSE" ] || { echo 'docker compose is required for validation' >&2; exit 2; }
[ -f "$ROOT/.dockerignore" ] || echo '[warn] .dockerignore missing (dependencies/secrets may enter build context)' >&2
if grep -Eq 'myproject|container_name: *myproject' "$ROOT/docker-compose.yml" "$ROOT/Dockerfile"; then
  echo 'template placeholder myproject found in deployment config' >&2; exit 1
fi
# Parse only; do not start. Supply a temporary dummy token in the child process only.
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
NAME="$(printf '%s' "$(basename "$ROOT")" | tr '[:upper:]_' '[:lower:]-' | tr -cd 'a-z0-9.-')"
PORTS="${HOST_PORT:-$(sed -n -E 's/.*HOST_PORT:-([0-9]+).*/\1/p' "$ROOT/docker-compose.yml" | head -1)}"; PORTS="${PORTS:-8080}"
ONTO_API_TOKEN=validation-only ONTO_HOST_PORT="$PORTS" HOST_PORT="$PORTS" PROJECT_NAME="$NAME" COMPOSE_PROJECT_NAME="$NAME" bash -c "cd '$ROOT' && docker compose -p '$NAME' config -q"
echo "[validate] deployment config ok for project=$NAME"
