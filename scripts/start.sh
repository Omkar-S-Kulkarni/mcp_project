#!/usr/bin/env sh
set -eu

# Run idempotent schema migrations and seed validation on every container boot.
alembic upgrade head
python -m backend.app.db.seed --strict

exec uvicorn backend.app.api.main:app --host 0.0.0.0 --port "${PORT:-8000}"
