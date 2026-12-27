# Reusable patterns

## Identity

- `myproject` is only a placeholder in a template, never a deployed name.
- Prefer exact `pyproject.toml` project name or package name; otherwise the
  repository directory / remote basename. Normalize Docker/Compose identifiers:
  lowercase, replace `_` with `-`, allow `[a-z0-9.-]`, trim punctuation.
- Compose:
  ```yaml
  name: ${COMPOSE_PROJECT_NAME:-onto-platform}
  services:
    app:
      image: ${PROJECT_NAME:-onto-platform}:local
      container_name: ${CONTAINER_NAME:-onto-platform}
      ports: ["${HOST_PORT:-8080}:${CONTAINER_PORT:-8100}"]
      volumes: ["app_data:/data"]
  volumes:
    app_data:
      name: ${PROJECT_NAME:-onto-platform}_data
  ```
- `.env.example` documents names/defaults; real `.env` is ignored and mode 600.

## Python PEP 621 Dockerfile

No `requirements.txt` required. Build wheel with `pip wheel --no-deps`; install
that wheel in runtime. Verify `pyproject.toml` package-data includes built
static assets when serving React from a wheel. Avoid external `# syntax` frontend
image pulls on restricted NAS Docker proxies; use a runnable base image and a
configurable build arg if a mirror is needed.

## Port check recipe

```bash
# tool exit semantics: 0 free/same project, 3 other owner, 2 invalid
bash scripts/check-port.sh "$NAS_HOST" "$PORT" "$COMPOSE_PROJECT"
```

Choose an occupied-port conflict code and increment only when the port is not
owned by the target project. Same-project replacement is acceptable only after
confirming the container name and compose labels; never `kill` or `docker rm -f`
an unknown process.

## Remote acceptance

1. `docker compose up -d --build` returned 0
2. `docker inspect --format '{{.State.Status}} {{.State.Health.Status}}' CONTAINER`
3. remote loopback health returns HTTP 200
4. Mac/LAN health returns HTTP 200
5. for protected LAN access, unauthenticated protected path does not return app
   data and authenticated path returns expected status
6. logs show no bind/auth/config fatal errors
7. report exact project name, remote root, port, image/container and any
   limitations; never print tokens/keys.
