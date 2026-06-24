# Container image for the FastAPI webhook server.
FROM python:3.14-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install dependencies first (better layer caching), then the package.
# The [redis] extra is included so the same image serves both the webhook and the
# RQ worker (queue mode); it's tiny and unused in inline mode.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[redis]"

# Run as a non-root user.
RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 8000

# Healthcheck hits the FastAPI /health endpoint.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health').status == 200 else 1)"

CMD ["uvicorn", "reviewer.entrypoints.webhook:app", "--host", "0.0.0.0", "--port", "8000"]
