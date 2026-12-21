# Build context: repository root (the image needs contracts/ as well as backend/).
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CONTRACTS_DIR=/srv/contracts

WORKDIR /srv/backend
COPY backend/requirements.lock ./
RUN pip install -r requirements.lock

COPY contracts/ /srv/contracts/
COPY backend/alembic.ini backend/pyproject.toml ./
COPY backend/alembic/ ./alembic/
COPY backend/app/ ./app/

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3)"

# Migrations are NOT run here; run `python -m app.cli migrate` once per deploy (see infra/docker-compose.yml).
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-graceful-shutdown", "20"]
