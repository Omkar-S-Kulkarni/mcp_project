FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY alembic.ini ./
COPY backend/ ./backend/
COPY data/twiggy_genie_v1/ ./data/twiggy_genie_v1/
COPY scripts/start.sh ./scripts/start.sh
RUN chmod +x ./scripts/start.sh

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000

CMD ["./scripts/start.sh"]
