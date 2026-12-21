# AI Form Assistant (POC)

Conversational form filling. You describe a project in chat; the assistant extracts values, asks one
focused question at a time for anything missing or unclear, and updates a live React form. Nothing is
submitted until you press **Confirm & submit**.

The model only *proposes* values. Deterministic code (trusted schema, option providers, validators and an
allow-listed patch protocol) decides what reaches the form.

```
React + TypeScript (Vite)          chat panel │ live form + table │ review/confirm
  FormStore (one reducer)  ── FormAssistantAdapter: validates + applies typed patches, acks them
        │ REST + SSE (fetch-based, Last-Event-ID resume)
FastAPI ── auth · rate limits · error envelope · correlation ids
  LangGraph (one graph, Postgres checkpoints)
    load_context → classify_intent → extract_candidates → resolve_values → deterministic_validate
    → build_patch → persist_pending_patch → ⏸ await_patch_ack → record_patch_applied
    → completeness_check → clarify ⏸ await_input  /  review_summary ⏸ → idempotent_submit
  Form engine (schema, conditions, options, validators, patches)   LLM adapter (ollama | openai_compatible | bedrock | mock)
PostgreSQL: sessions, drafts (every revision), chat, patches, audit, submissions, SSE events, graph checkpoints
```

## Status

| Phase | Exit criterion | State |
|---|---|---|
| 0 Foundation | stack starts, migrations, health | Done |
| 1 Form contract | schema, demo form + table, reducer/adapter, validators | Done |
| 2 LLM + graph | provider adapters, structured extraction, LangGraph, checkpoints | Done |
| 3 Patch loop | typed patches, revision checks, ack, highlighting, undo | Done |
| 4 Completion | missing-field flow, review, confirmation, idempotent submit | Done |
| 5 Hardening | errors, security, observability, E2E, deployment docs | Done, except the gaps listed below |

## Run it locally (no Docker)

Prerequisites on this Mac: Homebrew PostgreSQL 17 (running as a service), Ollama with `llama3` pulled,
Python 3.11+ (3.14 tested), Node 24.

```bash
# one-time
cp .env.example .env                      # then set DATABASE_URL's password, or keep the generated .env
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock -e ".[dev]"
.venv/bin/python -m app.cli migrate        # tables + LangGraph checkpoint tables + form seed
cd ../frontend && npm ci

# every time (two terminals)
cd backend  && .venv/bin/uvicorn app.main:create_app --factory --port 8000
cd frontend && npm run dev                 # http://localhost:5173
```

Health: `curl localhost:8000/health/ready` reports config, database, checkpoints and LLM separately.
API docs: http://localhost:8000/docs (disabled when `APP_ENV=production`).

## Switch the LLM provider

Only `.env` changes. Keys stay on the server; nothing LLM-related is ever a `VITE_` variable.

| Provider | Lines in `.env` |
|---|---|
| Ollama (default) | `LLM_PROVIDER=ollama` `LLM_BASE_URL=http://localhost:11434` `LLM_MODEL=llama3:latest` |
| OpenAI | `LLM_PROVIDER=openai_compatible` `LLM_BASE_URL=https://api.openai.com/v1` `LLM_MODEL=<model>` `LLM_API_KEY=<key>` |
| Azure OpenAI (v1 API), Groq, OpenRouter, vLLM | `LLM_PROVIDER=openai_compatible` with that service's base URL, model and key. Use `LLM_STRUCTURED_OUTPUT=json_object` if it lacks `json_schema` support |
| AWS Bedrock | `LLM_PROVIDER=bedrock` `AWS_REGION=<region>` `LLM_MODEL=<Bedrock model id>`; credentials from `AWS_PROFILE` or `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` |
| Mock | `LLM_PROVIDER=mock` (`APP_ENV` local/test only). Understands `label: value; label: value` |

Structured output per provider: Ollama uses grammar-constrained `format` (the JSON schema), OpenAI-compatible
uses strict `response_format: json_schema`, Bedrock forces a single tool whose input schema is the extraction
schema. All responses are parsed with Pydantic; malformed output gets one repair attempt, then a safe failure.

Local model notes (Apple M5, 24 GB): `llama3` 8B answers in about 3 to 25 s per turn and runs fully on the
GPU. `qwen3.8:27b` (18 GB) does not fit in GPU memory here and swapped heavily, so it is not the default.

## Docker Compose

Docker is not installed on the machine this was built on, so the images below have **not** been built or
run yet.

```bash
docker compose --env-file .env -f infra/docker-compose.yml up --build    # http://localhost:8080
```

Postgres (persistent volume) → `migrate` (one-off job) → backend (non-root, health check) → nginx serving
the built React app and proxying `/api` with SSE buffering off. Set `POSTGRES_PASSWORD` in `.env`. Containers
reach the host's Ollama at `host.docker.internal:11434`; set `COMPOSE_LLM_BASE_URL` for other providers.

## Tests

```bash
cd backend                                   # needs the form_assistant_test database (dropped and re-migrated per run)
.venv/bin/python -m pytest                   # unit + API integration (mock LLM, real Postgres)
.venv/bin/ruff check app tests && .venv/bin/ruff format --check app tests && .venv/bin/mypy app

cd frontend
npm test                                     # Vitest: patch engine, store/adapter, validation, SSE parser, components
npm run typecheck && npm run lint && npm run format:check && npm run build
npm run test:e2e                             # Playwright in installed Google Chrome; starts its own mock-LLM backend
```

Results at hand-over:

| Suite | Result |
|---|---|
| Backend pytest (unit + integration) | 68 passed |
| Backend ruff / mypy | clean / no issues in 47 files |
| Frontend Vitest | 26 passed |
| Frontend tsc / ESLint / Prettier / build | clean / clean / clean / built (81 kB gzipped JS) |
| Playwright E2E in Chrome | 5 passed, 3 consecutive runs |
| Live check with Ollama `llama3` | two natural-language turns filled 6 fields + 2 table rows and reached review |

Covered scenarios include all values in one message, progressive input, corrections (shown as before → after,
applied only on approval), ambiguous dates and owners (one-tap options), invented options, unknown field ids,
prompt injection, date-order violations, manual edits during generation (stale patch recomputed), a server-side
stale ack, LLM timeout, malformed output, duplicate sends, concurrent duplicate confirms (one submission),
other users and tenants (404), and resuming after a backend restart.

After changing an API model, regenerate the shared contracts. A test fails if you forget:

```bash
cd backend && .venv/bin/python -m app.cli export-contracts
cd ../frontend && npm run gen:api
```

## API

| Method and path | Purpose |
|---|---|
| `POST /api/v1/sessions` | Create a session for `form_id`; returns `session_id`, `schema_version`, `revision` |
| `GET /api/v1/forms/{form_id}/schema` | Versioned trusted schema |
| `GET /api/v1/forms/{form_id}/options/{field_id}?q=` or `?value=` | Trusted option search or lookup (owner autocomplete) |
| `GET /api/v1/sessions/{id}` | Resume: values, revision, validation, messages, pending patch, clarification or review, submission |
| `POST /api/v1/sessions/{id}/turns` | Save the user message (`client_message_id` dedupes) and start the graph; `202` |
| `GET /api/v1/sessions/{id}/events` | SSE: `status`, `assistant_message`, `clarification`, `patch_ready`, `patch_applied`, `patch_superseded`, `review`, `submitted`, `error`, `done`. Resume with `Last-Event-ID`; `?mode=poll` returns JSON |
| `POST /api/v1/sessions/{id}/patch-ack` | `patch_id`, `applied`, `new_revision`, `reason` (`applied`, `stale`, `rejected`, `invalid`), `rejected_operations` |
| `PUT /api/v1/sessions/{id}/draft` | Save manual edits with `base_revision` (optimistic concurrency) |
| `POST /api/v1/sessions/{id}/validate` | Authoritative validation and missing fields |
| `POST /api/v1/sessions/{id}/confirm` | Explicit submit with `idempotency_key` and `revision`; a repeated key returns the original result |
| `GET /health/live`, `GET /health/ready` | Liveness; readiness with per-dependency checks |

Errors always use
`{"error": {"code", "message", "correlation_id", "retryable", "details"}}`. Codes include `PATCH_STALE`,
`PATCH_PENDING`, `PATCH_NOT_PENDING`, `TURN_IN_PROGRESS`, `SESSION_NOT_FOUND`, `SESSION_SUBMITTED`,
`ALREADY_SUBMITTED`, `VALIDATION_FAILED`, `RATE_LIMITED`, `REQUEST_TOO_LARGE`, `LLM_UNAVAILABLE`,
`LLM_MALFORMED_OUTPUT`, `SERVICE_UNAVAILABLE` and `INTERNAL_ERROR`. Full schemas: `contracts/openapi.json`
and `contracts/schemas/`.

## Environment reference

| Variable | Default | Notes |
|---|---|---|
| `APP_ENV` | `local` | `staging`/`production` refuse to start with config problems |
| `DATABASE_URL` | | `postgresql+psycopg://user:pass@host:5432/db` |
| `CORS_ORIGINS` | `http://localhost:5173` | Comma-separated allow-list |
| `AUTH_MODE` | `development` | `development` (dev headers, local/test only) or `jwt` |
| `JWT_ISSUER`, `JWT_AUDIENCE`, `JWT_JWKS_URL`, `JWT_TENANT_CLAIM` | `tid` claim | Required for `jwt` |
| `LLM_PROVIDER` | `ollama` | `ollama`, `openai_compatible`, `bedrock`, `mock` |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | | Key optional for local endpoints |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_TEMPERATURE` | `45`, `2`, `0` | Bounded exponential backoff with jitter |
| `LLM_STRUCTURED_OUTPUT` | `json_schema` | `json_object` fallback for OpenAI-compatible servers |
| `AWS_REGION` (+ AWS credential chain) | | Bedrock |
| `MAX_MESSAGE_CHARS`, `MAX_TABLE_ROWS`, `SESSION_TTL_DAYS` | `8000`, `200`, `7` | |
| `RATE_LIMIT_TURNS_PER_MINUTE`, `RATE_LIMIT_SESSIONS_PER_MINUTE` | `20`, `10` | Per user, per process |
| `POSTGRES_PASSWORD`, `COMPOSE_LLM_BASE_URL` | | Docker Compose only |
| `VITE_API_BASE_URL`, `VITE_DEV_USER`, `VITE_DEV_TENANT` | same origin, `demo-user`, `demo-tenant` | Frontend; non-secret only |

## Repository layout

```
contracts/   forms/ (trusted form definitions), options/ (owner directory), openapi.json, schemas/
backend/     app/{api,core,form_engine,llm,graph,persistence,services}, alembic/, tests/{unit,integration}
frontend/    src/features/{assistant,forms}, src/shared/{api,components,lib}, e2e/
infra/       docker-compose.yml
```

To add a form, drop a new JSON definition in `contracts/forms/` (field types: text, textarea, number, date,
select, multi_select, checkbox, autocomplete, table; `visible_when`/`required_when` conditions; `date_compare`
and `table_unique` rules) and run `migrate` to seed it.

## Production gaps

- **Containers unverified.** Dockerfiles and Compose are written but have not been built here (no Docker).
- **Single instance.** Per-session graph locks, rate limits and SSE fan-out are in-process. Several replicas
  need Postgres advisory locks and a shared rate-limit store. SSE already works across instances by polling
  the events table every 2 s; `LISTEN/NOTIFY` would be cheaper.
- **Auth.** The JWT/JWKS path is implemented but untested against a real identity provider.
- **Providers.** OpenAI-compatible and Bedrock are tested with stubbed transports, not live accounts. Ollama
  was exercised live.
- **Accuracy gates not measured.** The blueprint's ≥95% field-mapping targets need a curated prompt set and an
  evaluation harness, which don't exist yet. With `llama3` 8B the model's intent label is unreliable (it is
  only a hint; submit handling is deterministic) and relative years needed explicit prompt help.
- **Data lifecycle.** Session expiry is enforced on access, but there is no purge job and no retention or
  deletion policy yet. Chat text is stored in full; audit payloads store field ids, not values.
  `llm_excluded` field-level redaction is supported but unused by the demo form.
- **Observability.** JSON logs with correlation ids, LLM latency and token counts exist, but there are no
  metrics or tracing exporters (OpenTelemetry/Prometheus).
- **Not built (optional in the blueprint).** A Playwright adapter for external or legacy UIs.
- **Before real user data:** a security review, dependency and image scans, load tests (SSE, LLM rate limits,
  DB pool), backup and restore drills, and a review of the LLM provider's data handling.
