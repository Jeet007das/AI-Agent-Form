# Demo host backend (lookups, validation, manual submission). Build context: repository root (see compose.yaml).
FROM python:3.14-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY services/host-api/requirements.lock /tmp/requirements.lock
RUN /opt/venv/bin/pip install -r /tmp/requirements.lock

FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH
COPY --from=deps /opt/venv /opt/venv
WORKDIR /srv
COPY services/host-api/app/ ./app/

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8200
HEALTHCHECK --interval=10s --timeout=4s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8200/health/ready', timeout=3)"

# Tables and synthetic master data are created idempotently at startup.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8200", "--timeout-graceful-shutdown", "20"]
