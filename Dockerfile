FROM node:22-bookworm-slim AS frontend
WORKDIR /web
COPY web/package*.json ./
RUN npm ci --no-fund --no-audit
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.11.2 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project && install -d -o 1000 -g 1000 /data
COPY backend/*.py backend/
COPY --from=frontend /web/dist web/dist
ENV BEETS_UI_FEED=/feed BEETS_UI_DB=/data/ui.sqlite PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "backend.app:app", "--host", "0.0.0.0"]
