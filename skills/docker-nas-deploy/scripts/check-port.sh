#!/usr/bin/env bash
# Usage: check-port.sh HOST PORT [COMPOSE_PROJECT]
# Exit 0: free or owned by same Compose project; 3: conflict; 2: usage.
set -euo pipefail
HOST="${1:?host required}"; PORT="${2:?port required}"; PROJECT="${3:-}"
[[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || { echo 'invalid port' >&2; exit 2; }
CONFLICT=0
# Check all listeners, including non-Docker processes (requires lsof on Linux; ss fallback).
OUT="$(ssh -o BatchMode=yes "$HOST" "if command -v lsof >/dev/null 2>&1; then lsof -nP -iTCP:$PORT -sTCP:LISTEN 2>/dev/null; else ss -ltn 'sport = :$PORT' 2>/dev/null | tail -n +2; fi" 2>/dev/null || true)"
if [ -n "$OUT" ]; then
  CONFLICT=1
fi
# Docker exposes containers bound to the port even if a host-level lsof check is not available.
DOCKERS="$(ssh -o BatchMode=yes "$HOST" "docker ps --format '{{.Names}}\t{{.Ports}}'" 2>/dev/null | awk -F '\t' -v p=":$PORT->" 'index($2,p){print}' || true)"
if [ -n "$DOCKERS" ]; then
  CONFLICT=1
  SAME=0
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    name="${line%%$'\t'*}"
    if [ -n "$PROJECT" ]; then
      if ssh -o BatchMode=yes "$HOST" "docker inspect --format '{{index .Config.Labels \"com.docker.compose.project\"}}/{{index .Config.Labels \"com.docker.compose.service\"}}' '$name'" 2>/dev/null | grep -Eqi "^${PROJECT}/([^/]+)$"; then SAME=1; else SAME=0; break; fi
    else SAME=0; break; fi
  done <<< "$DOCKERS"
  if [ "$SAME" -eq 1 ]; then CONFLICT=0; fi
fi
if [ "$CONFLICT" -eq 0 ]; then
  echo "[port] free or reusable for $PROJECT: $HOST:$PORT"
  exit 0
fi
echo "[port] CONFLICT at $HOST:$PORT${DOCKERS:+: $DOCKERS}" >&2
NEXT=$((PORT + 1)); while [ "$NEXT" -le $((PORT+20)) ] && [ "$NEXT" -le 65535 ]; do
  if ssh -o BatchMode=yes "$HOST" "! docker ps --format '{{.Ports}}' | grep -q ':$NEXT->'" 2>/dev/null; then echo "[port] candidate free port: $NEXT" >&2; break; fi
  NEXT=$((NEXT+1))
done
exit 3
