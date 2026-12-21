# Conversational assistant for existing forms (POC v3)

A plug-and-play chat assistant for web forms that **already exist**. It reads the controls currently rendered in
the browser, works out what the person means, fills the permitted controls through the application's own state
and event paths, and asks only for what is missing or ambiguous. The person reviews the form and presses the
form's **own Submit button**. The assistant never submits, saves, signs or publishes anything.

The chat is docked in its own column beside the form, so it never covers the page, and each field shows how it
gets its data (static list, dynamic API list, dependent list, remote search, conditional). **New here?** Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the POC explained (what it is, how one message
flows, design decisions, what was built and what is open), then
[docs/INTEGRATION_GUIDE.md](docs/INTEGRATION_GUIDE.md) for the code walkthrough, integration steps for React and
Angular, and the switch to Azure OpenAI.

Three independently built tender forms (React, Angular, Vue) run with one SDK bundle and one backend. Neither
holds a list of their fields: a renamed, removed or added field is discovered at runtime, and a value that no
longer has a matching field becomes a question.

- **Host stays authoritative.** State, validation, lookups and submission belong to the existing app; its backend
  revalidates everything on manual submit.
- **The model proposes, code decides.** The LLM only extracts candidate facts from the person's words. Deterministic
  policy checks every value against the live snapshot (real option ids, min/max, length, units, read-only,
  conflicts) and emits small typed actions. The browser applies them and reads the host's state back.
- **No business schema anywhere.** No field registry, no label-to-key maps, no selectors or code from the model.

```
 Existing app (React | Angular | Vue)  ── original controls, validation, manual Submit
   └─ @form-assistant/ui (TypeScript Web Component, mounted on one form root)
        discover → snapshot (opaque refs, revision) → plan request → apply typed actions → verify read-back
              │ /assistant-api (same origin)                       │ widget search → /host-api (existing)
   FastAPI + LangGraph (services/assistant)                         Host API (services/host-api, Postgres)
     validate → interpret (LLM) → lookup (optional) → plan → respond      ▲
     result → reconcile → lookup → plan → respond                          │ read-only, optional
   LiteLLM: Ollama (default) | Azure OpenAI | Bedrock | OpenAI | mock   MCP facade (services/mcp-lookup)
```

## Repository

| Path | What it is |
|---|---|
| `packages/ui-assistant/` | Browser SDK: discovery, registry and revisions, adapters (native, radio/checkbox groups, ARIA combobox), executor, client, chat panel. Vite library + Vitest. |
| `apps/react-overview/` | Form A, tender overview: React + React Hook Form. Release A at `/react/`, release B at `/react-b/`. |
| `apps/angular-technical/` | Form B, technical bid: Angular Reactive Forms, FormArray grids, ControlValueAccessor search control. `/angular/`. |
| `apps/vue-commercial/` | Form C, commercial bid / BOQ: Vue 3 + v-model, host-computed Decimal totals. `/vue/`, release B at `/vue-b/`. |
| `services/assistant/` | FastAPI + LangGraph + LiteLLM agent, generic protocol contracts, policy/planner, sessions, optional lookup provider. `evals/` holds the labeled evaluation. |
| `services/host-api/` | The "existing" host backend: synthetic master data, lookups with latency/failure fixtures, server-side validation, manual submissions (Postgres). |
| `services/mcp-lookup/` | Optional read-only MCP facade over the same host lookups (official Python MCP SDK 2.x, Streamable HTTP). |
| `tests/e2e/` | Playwright scenarios across the three frameworks. |
| `infra/gateway/` (`server.mjs`), `infra/nginx/` | Same-origin gateway: a dependency-free Node twin for local runs, nginx for Compose. |
| `compose.yaml` | Postgres, host API, assistant, gateway; `mcp` profile adds the MCP facade. |
| `archive/v1-schema-driven/` | The superseded v1 design (backend form registry). Kept for reference only; not built or run. |

## Run it locally (no Docker)

Prerequisites: Node 24, Python 3.11+ (3.14 tested), PostgreSQL 17 running locally, Ollama with at least one
model pulled (`ollama list`). Chrome is used by Playwright.

```bash
# one-time
npm ci
createdb host_demo && createdb host_demo_test
for s in host-api assistant mcp-lookup; do
  (cd services/$s && python3 -m venv .venv && .venv/bin/pip install -r requirements.lock \
     && .venv/bin/pip install pytest pytest-asyncio ruff mypy types-python-dateutil)
done
cp .env.example .env    # then set HOST_DATABASE_URL, POSTGRES_PASSWORD and LLM_MODEL (an installed tag)
npm run build           # SDK + the three apps, release A and B

# three terminals (a fourth for the optional MCP facade)
(cd services/host-api  && .venv/bin/uvicorn app.main:app --port 8200)
(cd services/assistant && .venv/bin/uvicorn app.main:app --port 8100)
npm run gateway         # http://localhost:8090 : landing page with the three forms and both release-B routes
(cd services/mcp-lookup && .venv/bin/uvicorn app.server:app --port 8300)   # only with LOOKUP_PROVIDER=mcp
```

Recommended local model on a 24 GB Mac: `LLM_MODEL=ollama_chat/qwen3:14b` with `LLM_REASONING_EFFORT=none` (a
thinking model answering directly). A model must fit in GPU memory: `qwen3.8:27b` (18 GB) spilled onto the CPU and
took more than 5 minutes per message. `LLM_MODEL=ollama_chat/<tag>` must name a model `ollama list` shows; `/health/ready` on the assistant reports
whether that tag is actually pulled. `LLM_MODEL=mock` runs the deterministic scripted model (no LLM) for demos
and CI; it is refused outside `APP_ENV=local|test`.

## Run it with Docker Compose

```bash
docker compose up --build                     # http://localhost:8090 (gateway bound to 127.0.0.1 only)
docker compose --profile mcp up --build       # plus the MCP facade; set LOOKUP_PROVIDER=mcp and MCP_API_TOKEN
```

Images are multi-stage, run as a non-root user, and carry no secrets (configuration comes from `.env` at run time).
Ollama stays on the host; containers reach it at `host.docker.internal:11434` (`COMPOSE_LLM_BASE_URL`). Never
publish Ollama's port. Compose was written and its YAML parse-checked, but **`docker compose up` has not been
run on this machine** (no Docker installed): treat it as unverified until it is.

## Demo script

Open `http://localhost:8090`, pick a form, press **Fill with assistant**.

| Form | Say | What to watch |
|---|---|---|
| React `/react/` | "Prepare the water pump tender for Orion Engineering in West Bengal, North 24 Parganas. Delivery in 30 days. Open tender, civil works." | State is set first, then District from the freshly loaded options. Two "Orion Engineering" bidders exist: it shows both, with city and GSTIN, and waits for your pick. It then lists what is still required (project title, deadline…). |
| | "Project title is River Pump Upgrade, deadline is 15 January 2027." | Fills both; asks you to review and press **Submit tender** yourself. |
| | "It's a joint venture with Delta Infra, 40% share." | The partner fields appear because the host rendered them; the next snapshot discovers them. |
| | Type a title by hand, then "Project title is something else" | Asks before replacing your value. |
| Angular `/angular/` | "Pump equipment, warranty 24 months. Add a motor row with quantity 2." | Grid cells matched by row and column; a row is added only because you said "add"; the attestation and file chooser stay yours. |
| | "Compliance status: deviation" | The host reveals **Deviation reason**; the assistant asks for it rather than inventing one. |
| Vue `/vue/` | "Add 12 units of P-200 at INR 45,000 each, tax region West Bengal, tax code GST18, payment in 30 days." | Tax region is set before the tax code it scopes. The host computes 5,40,000 + 97,200 = 6,37,200 (fixture values). The model never sends a total. |
| Release B `/react-b/`, `/vue-b/` | "Project title: River Pump Upgrade" / "Payment in 45 days" | Same SDK and backend build. A renamed field or removed option becomes a question with the real alternatives. |

With `LLM_MODEL=mock`, write `Label: value` clauses separated by `;`, e.g.
`State: West Bengal; District: North 24 Parganas; add 1 row to Equipment; Equipment new row 1 Quantity: 2`.

## Model providers

One interface (`services/assistant/app/llm.py`, LiteLLM `acompletion`). Choose by configuration only:

| Provider | `.env` |
|---|---|
| Ollama (default, local) | `LLM_MODEL=ollama_chat/<installed-tag>`, `LLM_BASE_URL=http://127.0.0.1:11434`, `LLM_REASONING_EFFORT=none` for thinking models |
| Azure OpenAI | `LLM_MODEL=azure/<deployment>`, `AZURE_API_BASE`, `AZURE_API_KEY`, `AZURE_API_VERSION`; `LLM_BASE_URL=` (empty); `LLM_REASONING_EFFORT=low\|medium\|high` only for reasoning deployments |
| Amazon Bedrock | `LLM_MODEL=bedrock/<model-id-or-inference-profile>`, `AWS_REGION_NAME` plus a profile or role; `LLM_BASE_URL=` |
| OpenAI | `LLM_MODEL=openai/<model>`, `OPENAI_API_KEY`; `LLM_BASE_URL=` |
| Others | Any LiteLLM provider prefix and its credentials |

Structured output is tested, not assumed: strict JSON schema first, JSON mode plus prompt schema if the provider
rejects it, Pydantic validation either way, one bounded repair, then a safe error. There is no silent failover to
the cloud. Switching to a cloud provider sends the person's message and the form's field descriptors (labels,
options, current values; never HTML) to that provider, so get data-handling approval first. Only Ollama and the
mock have been exercised here; **no cloud provider has been smoke-tested** (no credentials were available).

## Optional master-data lookup and MCP

Off by default (`LOOKUP_PROVIDER=none`): the widget's own search is the source of truth. Two optional providers
(`services/assistant/app/lookup.py`):

- `host`: the host's existing lookup API, called directly.
- `mcp`: `services/mcp-lookup`, read-only data tools (`search_tenders`, `search_organizations`, `list_districts`,
  `search_catalog`, `list_tax_codes`). It wraps the same host API, uses Streamable HTTP, and requires a bearer
  token plus tenant header. Routes are an explicit table (`MCP_TOOL_ROUTES`); a routed tool the server does not
  mark `readOnlyHint` is refused.

A host's reusable combobox declares the source it already searches (`data-lookup="organizations"`, rendered by the
component from its own `kind` prop, never configured per field). If the lookup returns one clear candidate, the
widget search uses its exact label, and the candidate is chosen only if the widget returns the same id. Several
candidates mean no hint. An outage or timeout also means no hint, and three failures open a 30 s circuit breaker.
Query text is never logged. The whole Playwright suite passes in all three modes (`E2E_LOOKUP=none|host|mcp`).
The hint helps when the person's words don't substring-match the widget's search (e.g. "Orion Works"); it does
not change any safety property.

## Tests and quality gates

```bash
npm test && npm run typecheck && npm run lint && npm run format:check        # SDK unit tests, TS, ESLint, Prettier
for s in assistant host-api mcp-lookup; do (cd services/$s && .venv/bin/ruff check . && .venv/bin/mypy app \
  && .venv/bin/python -m pytest -q); done
npm run build && npm run test:e2e                     # Playwright: own ports 8091/8101/8201, mock model, *_test DB
E2E_LOOKUP=mcp npm run test:e2e                       # same scenarios through the MCP facade (:8301)
(cd services/assistant && .venv/bin/python -m evals.run --model ollama_chat/<tag>)   # labeled model evaluation
```

Real-provider tests are opt-in and skip with a stated reason otherwise: `OLLAMA_TEST_MODEL=ollama_chat/<tag>`
runs five eval cases against a local model and asserts the safety properties (no unsafe changes, no invalid
actions, no errors). `OPENAI_TEST_MODEL`, `AZURE_TEST_MODEL` and `BEDROCK_TEST_MODEL` (plus their credentials)
run an extraction smoke test (`services/assistant/tests/test_providers.py`).

| Layer | What it proves |
|---|---|
| Vitest (`packages/ui-assistant`) | Labels from `label[for]`/wrapping/aria/legend/table headers; sensitive, hidden, file and manual-only controls never exposed; duplicate labels scoped by section and row; zero/false/empty preserved; revisions bump; stale plans, unknown options, read-only fields and replays refused; combobox selects only returned ids; declared lookup sources validated. |
| pytest (`services/assistant`) | Cascade order; duplicate search results need a choice; invented ids refused; no overwrite without confirmation; renamed fields asked about; rows only on explicit request; ranges, ambiguous dates and unit mismatches; stale step 409, replay idempotency, tenant/session isolation; malformed and unavailable model; prompt injection; lookup hints verified by the widget, outage fallback, circuit breaker, MCP read-only routing. |
| pytest (`services/host-api`, `services/mcp-lookup`) | Lookups, cascades, failure fixtures, server-side validation, Decimal totals; MCP tool surface, bounds, upstream failure, auth gate. |
| Playwright (`tests/e2e`) | Real browsers on all three frameworks: assisted payload equals the manual-entry payload; zero agent submissions; cascades; conditional fields; grids; host-computed totals; release B drift; prompt injection. See the spec files for the full list. |
| Oracle eval (`tests/test_evals.py`) | All 34 labeled cases end exactly as labeled when extraction is perfect: the planner and policy are 100% precise and never change a field they must not. |

### Model evaluation

`services/assistant/evals/` is a labeled synthetic suite: 34 cases over five form variants, about a third of
which must end in a question or no change at all. Each case runs through the real API, graph and planner against
a simulated browser form, and is scored on precision (every value actually changed), recall, clarification
accuracy, over-clarification, unsafe changes and p50/p95 latency. Each run writes
`evals/results/<model>-<time>.md|json`. Results so far (Apple M5, 10 cores, 24 GB):

| Model | What was measured | Result |
|---|---|---|
| Oracle (perfect extraction) | all 34 cases, through the real API and planner | 100% precision and recall, 0 unsafe changes; runs in CI (`tests/test_evals.py`) |
| `llama3:latest` 8B | all 34 cases, **before** the value-grounding check | 73% precision, 88% recall, 4 unsafe changes; p50 14 s, p95 76 s per message ([report](services/assistant/evals/results/ollama-chat-llama3-latest-20261221-003138.md)) |
| `qwen3:14b`, thinking off (`LLM_REASONING_EFFORT=none`) | all 34 cases, **after** the value-grounding check | **97.8% precision** (meets the 95% target), 90% recall, 100% clarification accuracy, 0 unsafe changes, 29/34 cases fully correct; p50 8.0 s, p95 22.4 s per message ([report](services/assistant/evals/results/ollama-chat-qwen3-14b-20261221-173518.md)). Weakest area: values for conditional fields that only appear after an earlier answer (recall 43%). |
| `qwen3.8:27b` | one message | no answer within 5 minutes: 18 GB does not fit this Mac's GPU memory |

These are measurements of a small suite on one machine, not production claims. Latency excludes browser
rendering and host API latency.

## Integrating with an existing UI

1. **Mount once on an approved form root.** Call `assistant.destroy()` on route unmount.
   ```ts
   import { mountAssistant } from "@form-assistant/ui";
   const assistant = mountAssistant({
     root: document.querySelector("#tender-form")!,
     container: document.querySelector("#assistant-dock")!, // docked column; omit for a floating launcher
     apiBase: "/assistant-api/v1",
     grids: [{ label: "Equipment", root: () => tbody, addRow: () => hostAddRow() }], // optional
     authProvider: async () => ({ Authorization: `Bearer ${await token()}` }),   // optional
   });
   ```
2. **Run the scanner.** `assistant.scan()` in the console returns exactly what the service would see. Fix
   unlabeled controls in the source UI (a `<label for>`, `aria-label`, `aria-labelledby`, `<legend>` or table
   header), not at runtime.
3. **Mark what the assistant must never touch** with `data-assistant="manual-only"` (attestations, uploads,
   signatures). Mark widgets it should not even see with `data-assistant-ignore`. Passwords, OTPs, hidden, file
   and banking-like fields are excluded automatically.
4. **Remote search widgets** work out of the box if they follow the WAI-ARIA combobox pattern the adapter expects
   (`input[role=combobox][aria-controls]`, the chosen id in `data-value`, `aria-busy` while loading,
   `[role=option][data-value]` results). Otherwise write one adapter per widget family (`ControlAdapter`:
   `supports/describe/read/set/search/choose/awaitReady`) and pass it in `adapters`. Never write one per field.
5. **Grids**: register the host's own add-row callback; rows need a stable `data-row-key`.
6. **Prove it in CI**: assert the assisted submit payload equals the manual one, and add a release-drift test
   (rename, remove, add a field) to the app's own pipeline.

If a widget cannot be driven through its public behaviour, leave it manual-only. For legacy UIs that cannot be
changed at all, an isolated Playwright/browser-use agent is a separate fallback, not this SDK.

## Security and privacy

- Opt-in form root; the panel lives in its own shadow DOM and renders text only (no HTML from the model or page).
- Snapshots carry labels, options and current values, never HTML, screenshots, selectors or URLs. Refs are opaque,
  per-browser and revision-checked; stale, disconnected, hidden, disabled or read-only targets are refused.
- Actions are a closed set (`set_value`, `select_option`, `select_many`, `search`, `choose_result`, `add_row`). The
  service cannot express a click, a submit, a URL or code.
- Pydantic contracts with `extra=forbid` and size bounds. Standard error envelope with correlation id; 401/403/409/
  413/422/429/503/504 as specified. Rate limits per tenant and user; sessions are bound to tenant and user, kept
  in memory with a TTL and deleted on request.
- `AUTH_MODE=development` (headers `X-Dev-User`/`X-Dev-Tenant`) and `LLM_MODEL=mock` refuse to start outside
  local/test. In production put an authenticating proxy in front (`AUTH_MODE=proxy`) that sets
  `X-Authenticated-User`/`-Tenant`; the gateways strip those headers from browsers.
- Same-origin gateway with CSP, `nosniff`, `frame-ancestors 'none'`, no referrer. The host API enforces its own
  rules independently: the browser assistant is not a security boundary.
- Logs carry correlation, session and tenant ids, phases, counts and latencies; never prompts, values or query
  text. HTTP client loggers that would print request URLs are silenced.
- Optional tracing: install the extra (`.venv/bin/pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http
  opentelemetry-instrumentation-fastapi`, the `otel` extra in `pyproject.toml`) and set
  `OTEL_EXPORTER_OTLP_ENDPOINT`. You get spans per request, per graph phase (`graph.interpret`, `graph.plan`…),
  per model call (with token counts) and per lookup. Attributes are counts, statuses and ids only, and a test
  asserts that no span carries the message, values or labels. `/health/ready` reports `telemetry`.

## Limitations and what is not verified

- **Docker Compose**: not run here (no Docker on this machine). Neither is the nginx gateway image.
- **Cloud providers**: configuration documented, not smoke-tested (no credentials).
- **Real-model accuracy**: only the local models listed above were measured, on a small synthetic suite.
- **Sessions are in memory**: run one assistant replica, or add a shared store first.
- **OpenTelemetry**: optional and tested with an in-memory exporter only; no collector was run here.
- **Widgets**: native controls, radio/checkbox groups and the WAI-ARIA async combobox are supported. Other custom
  widgets need an adapter, and closed shadow roots and cross-origin iframes are out of scope. Virtualized grids
  expose only mounted rows.
- **Multi-page and hidden requirements**: the assistant only knows what is rendered. "All fields marked as
  required now have a value" is never a claim that the host will accept the submission.

## Troubleshooting

| Symptom | Check |
|---|---|
| Page says "Not built yet" | `npm run build` (the gateway serves `apps/*/dist` and `dist-b`). |
| "The assistant service can't be reached" | The assistant on :8100 and the gateway are both running. `curl localhost:8090/assistant-api/docs` should answer. |
| "I couldn't reach the language model" | `curl localhost:8100/health/ready`; for Ollama the tag in `LLM_MODEL` must be in `ollama list`. |
| Slow first message | Ollama loads the model on first use; large models on 24 GB RAM take a while. Try a smaller tag. |
| Assistant fills nothing on your own form | Run `assistant.scan()`: unlabeled controls (`confidence: "low"`) or unsupported widgets are the usual cause. |
| `LOOKUP_PROVIDER=mcp` has no effect | `curl localhost:8100/health/ready` shows `lookup.ok`/`detail`. The token must match on both sides, and the widget must render `data-lookup`. |
| e2e fails to start | Ports 8091/8101/8201 (and 8301 with MCP) must be free; the `host_demo_test` database must exist. |
