# Dependabot updates every FROM line, so keep each version there.
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM node:26-slim AS frontend
WORKDIR /web
COPY web/package*.json ./
RUN npm ci --no-fund --no-audit
COPY web/ ./
RUN npm run build

FROM python:3.15-slim
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    uv sync --locked --no-dev --no-install-project --no-cache --compile-bytecode \
    && install -d -o 1000 -g 1000 /data
COPY backend/*.py backend/
COPY worker/pyproject.toml worker/
COPY --from=frontend /web/dist web/dist
ENV BEETS_UI_FEED=/feed BEETS_UI_DB=/data/ui.sqlite PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
EXPOSE 8000
HEALTHCHECK --start-period=30s --start-interval=1s CMD ["/app/.venv/bin/python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8000/', timeout=5)"]
CMD ["/app/.venv/bin/uvicorn", "backend.app:app", "--host", "0.0.0.0"]
