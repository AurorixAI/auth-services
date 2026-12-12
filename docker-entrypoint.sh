#!/bin/sh
# R1-B 4.3: the migrations are applied ONCE, here, before the server (gunicorn with several workers) starts. A worker only checks the head (src/core/schema_head.py).
# A failed migration stops the container (set -e), the server never starts on an old schema.
set -e
cd /app
alembic upgrade head
exec "$@"
