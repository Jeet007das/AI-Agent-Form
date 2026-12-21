# Conversational form assistant (FastAPI + LangGraph + LiteLLM). Build context: repository root (see compose.yaml).
FROM python:3.14-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY services/assistant/requirements.lock /tmp/requirements.lock
RUN /opt/venv/bin/pip install -r /tmp/requirements.lock

FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    LITELLM_LOCAL_MODEL_COST_MAP=True
COPY --from=deps /opt/venv /opt/venv
WORKDIR /srv
COPY services/assistant/app/ ./app/

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8100
# Liveness only: readiness also probes the model provider, which may legitimately be down.
HEALTHCHECK --interval=10s --timeout=4s --start-period=30s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/health/live', timeout=3)"

# Sessions live in memory: run a single replica (see README, "Known gaps").
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-graceful-shutdown", "20"]
