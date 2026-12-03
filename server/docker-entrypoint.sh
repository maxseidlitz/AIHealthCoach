#!/bin/sh
# Apply pending migrations, then hand PID 1 over to uvicorn.
set -eu
cd /app
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 "$@"
