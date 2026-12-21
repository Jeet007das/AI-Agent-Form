# Optional read-only MCP facade over the host's master-data lookups. Build context: repository root.
# Started only with the compose "mcp" profile; the assistant uses it when LOOKUP_PROVIDER=mcp.
FROM python:3.14-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY services/mcp-lookup/requirements.lock /tmp/requirements.lock
RUN /opt/venv/bin/pip install -r /tmp/requirements.lock

FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH
COPY --from=deps /opt/venv /opt/venv
WORKDIR /srv
COPY services/mcp-lookup/app/ ./app/

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8300
HEALTHCHECK --interval=10s --timeout=4s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8300/health/live', timeout=3)"

CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8300", "--timeout-graceful-shutdown", "10"]
