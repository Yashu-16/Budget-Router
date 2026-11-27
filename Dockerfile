# syntax=docker/dockerfile:1.7

# ---- 1. dashboard ---------------------------------------------------------
FROM node:22.12.0-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- 2. server ------------------------------------------------------------
FROM python:3.12.8-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /usr/local/bin/uv

WORKDIR /app/server
COPY server/pyproject.toml server/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY server/ ./
RUN uv sync --frozen --no-dev
COPY config/ /app/config/
COPY --from=web /web/dist ./app/static

ENV PATH="/app/server/.venv/bin:$PATH" \
    APP_ENV=production \
    DATABASE_URL=sqlite:////data/router.db
EXPOSE 8080
# Migrations first, then the app. /data is the persistent volume (SQLite ledger).
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8080 --proxy-headers --forwarded-allow-ips '*'"]
