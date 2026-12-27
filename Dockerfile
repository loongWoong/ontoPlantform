ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE} AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build
RUN python -m pip install --no-cache-dir "setuptools>=68" wheel

COPY pyproject.toml README.md ./
COPY src ./src
# Build the wheel from the committed React bundle.  The runtime image has no
# source tree or Node dependency, so the console is still served by /api.
RUN python -m pip wheel --no-deps --wheel-dir /wheels .

FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/app \
    DB=/data/platform.db \
    ONTO_CODE_DIR=/data/code

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin onto \
    && mkdir -p /data /app \
    && chown -R onto:onto /data /app
WORKDIR /app

COPY --from=build /wheels /wheels
RUN python -m pip install --no-cache-dir --no-index --find-links=/wheels onto-platform
USER onto

VOLUME ["/data"]
EXPOSE 8100
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/api/health', timeout=2)" || exit 1

CMD ["sh", "-c", "exec onto-api --host 0.0.0.0 --port 8100 --db \"${DB:-/data/platform.db}\""]
