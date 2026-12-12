# ==============================================================================
# ALGO V1 - Production Dockerfile
# Multi-stage build for optimized image size
# ==============================================================================

# Stage 1: Builder
FROM python:3.11-slim AS builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Create virtual environment
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Install Python dependencies
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir pip==26.2.1 && \
    pip install --no-cache-dir -r requirements.txt -c constraints.txt

# ==============================================================================
# Stage 2: Production
# ==============================================================================
FROM python:3.11-slim AS production

# Security: run as non-root user
RUN groupadd -r algo && useradd -r -m -g algo algo

WORKDIR /app

# Install runtime dependencies only
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get clean

# Copy virtual environment from builder
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy application code
COPY --chown=algo:algo . .

# Remove unnecessary files
RUN rm -rf tests/ .git/ .github/ *.md .env* Dockerfile* docker-compose*

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    APP_ENV=production

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# Switch to non-root user
USER algo

# R1-B 4.3: the entrypoint applies the migrations once (alembic upgrade head), then `exec`s the command below. No --preload: the database
# connection is created at import time (src/core/database.py), so every worker must import the application itself.
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["gunicorn", "src.api.main_v2:app", \
     "--worker-class", "uvicorn.workers.UvicornWorker", \
     "--workers", "2", \
     "--bind", "0.0.0.0:8000", \
     "--timeout", "120", \
     "--keep-alive", "5", \
     "--worker-tmp-dir", "/dev/shm", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]
