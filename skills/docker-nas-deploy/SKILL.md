---
name: docker-nas-deploy
description: >-
  Containerize a local source project and deploy it to a remote Docker host or
  NAS over SSH. Use when the user asks to containerize, add Dockerfile /
  docker-compose, push/deploy to a NAS, preserve the real project name instead
  of a template such as myproject, or avoid host port conflicts during deploy.
  Includes port-occupancy checks, project-named Compose/container defaults,
  Python PEP 621 support, health checks and safe SSH sync/build scripts.
---

# Docker NAS deploy

Build a reproducible local-project → SSH sync → remote Docker build/run loop.
**Never hard-code `myproject`**: derive project identity from the local checkout,
package metadata or Git repository. Keep the user's actual project name in the
remote directory, Compose project name, image and container.

## Ground rules

1. Treat the project root as the repository containing `pyproject.toml`,
   `package.json`, `Dockerfile`, `docker-compose.yml` or `.git`. Resolve it
   with `git rev-parse --show-toplevel`; do not use the caller's `/tmp` or
   shell directory accidentally.
2. Inspect existing deployment files before editing. Preserve unrelated files
   and do not commit `.env`, databases, build caches or dependency trees.
3. Use SSH/SCP configured by the user (`BatchMode`, known host). Do not print
   secret values, tokens, SSH keys or `.env` contents.
4. Never kill an arbitrary process on a busy port. A port is reusable only if
   it is owned by the same Compose service/project (planned replace); otherwise
   choose the next free port (`8080`, `8081`, …) and persist it in env/config.
5. The container bind host must be reachable from the user’s LAN if remote
   browser access is wanted. Do not expose an application with no
   authentication: check the app’s non-loopback security rule and configure
   its supported secret auth, or keep it bound to NAS loopback and document a
   safe tunnel/reverse proxy.
6. Build and verify in a throwaway/isolated context first when the stack is
   unfamiliar. Run a health probe from the remote host after recreate; a
   `docker compose up` exit 0 is not enough.

## Discovery (read-only)

```bash
PROJECT_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
NAME="$(git -C "$PROJECT_ROOT" remote get-url origin 2>/dev/null | sed -E 's#.*/##; s#\\.git$##')"
[ -n "$NAME" ] || NAME="$(basename "$PROJECT_ROOT")"
NAME="$(printf '%s' "$NAME" | tr '[:upper:]_' '[:lower:]-' | tr -cd 'a-z0-9.-')"
[ -n "$NAME" ] || { echo 'cannot derive project name' >&2; exit 1; }
printf 'project=%s root=%s\\n' "$NAME" "$PROJECT_ROOT"
```

Use the real package/repository name from the manifest when present. Normalize
only for RFC-safe container/Compose names; retain the original spelling in
the remote directory if the user asked for it.

Inspect:

```bash
find "$PROJECT_ROOT" -maxdepth 2 -type f \( -name 'Dockerfile*' -o \
  -name 'docker-compose*.yml' -o -name 'compose*.yml' -o -name 'package.json' \
  -o -name 'pyproject.toml' -o -name 'requirements*.txt' -o -name 'go.mod' \)
sed -n '1,180p' "$PROJECT_ROOT/start-api.sh" 2>/dev/null || true
```

Determine runtime command, exposed container port, browser/static frontend
build path, health URL, auth mode and persistent data/code directories.
For Python PEP 621 projects (`pyproject.toml` without requirements.txt), build
a wheel from `pyproject.toml` + package source and install that wheel in the
runtime image; do not use a nonexistent `requirements.txt` template.

## Port reservation check

Before selecting a host port, verify local Compose environment and remote Docker:

```bash
# Read-only remote check. A same-project container already publishing the port
# can be recreated; any other process/container is a conflict.
ssh -o BatchMode=yes "$NAS_HOST" \
  "docker ps --format '{{.Names}} {{.Ports}}'; docker compose -p $NAME ps 2>/dev/null || true"
```

Use the bundled `scripts/check-port.sh HOST PORT [PROJECT]`. It exits 0 only if
HOST:PORT is free or already owned by the same Compose project/service; exits
3 for another owner/process, 2 for invalid input. When conflict=3 choose a free
port (for example increment from `${ONTO_HOST_PORT:-8080}`) and write it to the
ignored `.env`, never overwrite the occupied port. Confirm the chosen port on
both the remote host and from the Mac with curl where available.

For local port checks, inspect the exact TCP listener (`lsof -nP -iTCP:PORT
-sTCP:LISTEN` on macOS; `ss -ltnp` on Linux) and compare the process/container.
Do not infer a free port from `docker ps` alone; other non-Docker users may own
it.

## Containerization defaults

- `Dockerfile`: multi-stage if a frontend build is needed; use a pinned/runtime
  slim base image; install only the built artifact; non-root user; healthcheck
  against a real endpoint; no credentials baked into layers.
- `docker-compose.yml`: use top-level `name: ${COMPOSE_PROJECT_NAME:-<real-name>}`
  when Compose supports it, image/container names derived from the project,
  `${HOST_PORT}:${CONTAINER_PORT}`, named volume for DB/runtime/code, restart
  policy and `${ENV_VAR:?required}` for required secrets.
- `.dockerignore`: exclude `.git`, local database, `.env`, caches, dependency
  trees and deploy temp archives. Keep all files required for the Dockerfile
  (for example `README.md` when `pyproject.toml` reads it).
- If Docker Hub is unavailable on NAS, support a configurable Python base-image
  mirror via a build arg (`PYTHON_IMAGE`); verify the mirror is reachable before
  spending time on build. Never silently fallback to unauthenticated LAN app
  access just because the container starts.
- For this project’s React console, rebuild `npm --prefix frontend run build`
  when frontend source changed, then synchronize the built `web/dist` before
  Docker build (use `ONTO_BUILD_FRONTEND=1`).

Run `scripts/validate-deploy.sh PROJECT_ROOT` to assert Dockerfile/Compose/ignore
exist, required secret interpolation is present and Compose resolves with a
non-default project name (using a temporary token only for config parsing).

## Sync, build and remote verification

Use `scripts/deploy-nas.sh PROJECT_ROOT NAS_HOST [REMOTE_NAME]`, which:

1. derives project/container/compose names (no `myproject`);
2. checks the chosen host port on the remote host and skips a conflicting port
   unless it is owned by this same project; exits 3 with candidates instead of
   killing anything;
3. uploads a source archive excluding `.git`, databases, caches, `.env` and
   dependency folders;
4. installs `.env` with mode 600 when supplied locally, or refuses to overwrite
   missing remote secret configuration;
5. runs `docker compose up -d --build` in the remote project directory;
6. polls `http://127.0.0.1:HOST_PORT<HEALTH_PATH>` and prints remote health +
   LAN URL (never prints secret values).

If the remote directory is a Git checkout, pull with `--ff-only` first; if the
NAS cannot reach GitHub, use the SCP archive path. Preserve locally tracked
files and never wipe remote data volumes on redeploy.

Run `scripts/deploy-nas.sh` from this skill, or adapt the same commands in the
project’s `scripts/deploy_nas.sh`. Required example:

```bash
PORT="$(... first free host port ...)"
export HOST_PORT="$PORT"
export COMPOSE_PROJECT_NAME="$NAME"
export CONTAINER_NAME="$NAME"
export HEALTH_PATH="/api/health"
# Load secrets from an untracked file or prompt without echo; never inline.
./scripts/deploy-nas.sh "$PROJECT_ROOT" "user@nas-host" "$NAME"
```

For LAN browser access, verify `GET /api/health` and an unauthenticated
protected endpoint does not leak data; fix the application’s supported token
entry/security configuration in source and rebuild before claiming success.
Use a real headless-browser check where installed (token entry → submit →
protected page). Keep the final report explicit about what was locally tested,
what was deployed, and any limits.

## Reference

- `references/PATTERNS.md`: project-name derivation, Compose examples, Python
  wheel Dockerfile and health/auth checklist.
- `scripts/check-port.sh`: read-only remote port occupancy.
- `scripts/validate-deploy.sh`: static deployment validation.
- `scripts/deploy-nas.sh`: generic sync/build/health wrapper.
