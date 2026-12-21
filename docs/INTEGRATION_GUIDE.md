# Integration guide: adding the form assistant to an existing app

For engineers who will plug the assistant into an existing React or Angular application (Vue works the same way).
It covers the architecture, the tools, a walkthrough of the code, the integration steps, and how to switch the model
from local Ollama to Azure OpenAI.

---

## 1. What you are integrating

A chat panel that sits **beside** an existing form. The person describes what they want in plain words; the
assistant fills the form's own controls, asks when something is missing or ambiguous, and leaves the final
**Submit** to the person. Your form, its validation and its backend stay exactly as they are.

Three pieces:

| Piece | Where it runs | What it is |
|---|---|---|
| **Browser SDK** `@form-assistant/ui` | In your app's page | A TypeScript library (one ES module). It reads the form, shows the chat panel, and applies the assistant's actions through the form's normal events. |
| **Assistant service** | Your backend network | Python FastAPI + LangGraph. Turns a message plus a description of the form into small, checked actions. Holds no business schema. |
| **LLM provider** | Local or cloud | Ollama locally; Azure OpenAI, AWS Bedrock or OpenAI by configuration (LiteLLM). |

Optional: a read-only **lookup provider** (your existing lookup API, or an MCP server) that gives the assistant
hints for search fields. Off by default.

## 2. Architecture

```
┌──────────────────────── Existing web app (React / Angular / Vue) ─────────────────────────┐
│  Your form: controls, validation, Submit                │  Assistant panel (docked column) │
│       ▲  values go in through the form's own events     │  @form-assistant/ui              │
│       └──────────── adapters (native, ARIA combobox, grid) ◄── executor ◄── typed actions   │
└──────────────────────────────────────┬────────────────────────────────────────────────────┘
                                       │ same-origin  /assistant-api/v1/turn  (message + field snapshot)
                                       ▼
┌──────────────── Assistant service (services/assistant) ────────────────┐      ┌──────────────┐
│ FastAPI ─ auth, rate limit, size limits, correlation ids                │      │ Ollama       │
│ LangGraph: validate → interpret ──────────────────────────────────────────────►│ Azure OpenAI │
│            → lookup (optional) → plan (deterministic policy) → respond  │ LiteLLM │ Bedrock …   │
│ Sessions: in memory, TTL, bound to tenant + user                        │      └──────────────┘
└─────────────────────────────────────────────────────────────────────────┘
        Your existing APIs (lookups, validation, submission) are untouched and stay authoritative.
```

**Trust boundaries.** The browser never sends HTML, screenshots or selectors: only a list of visible fields (label,
type, current value, options, limits). The service never sends code, URLs or clicks: only six typed actions on
opaque field references. The model only *extracts* what the person said; plain code decides what is valid.

## 3. Tools and technology

| Layer | Technology | Version used |
|---|---|---|
| Browser SDK | TypeScript (strict), Web Components (shadow DOM), Vite library mode | TS 5.9, Vite 8 |
| Host fixtures | React 19 + React Hook Form 7; Angular 21 Reactive Forms; Vue 3.5 | see each `apps/*/package.json` |
| Assistant service | Python, FastAPI, Pydantic v2, LangGraph, LiteLLM, HTTPX | Python 3.11+ (3.14 tested) |
| Model (local) | Ollama with an installed model (`qwen3:14b`, `llama3:latest`, …) | Ollama 0.32+ |
| Model (cloud) | Azure OpenAI (or Bedrock, OpenAI) through LiteLLM | configuration only |
| Optional lookup | Official Python MCP SDK 2.x, Streamable HTTP | `mcp==2.4.0` |
| Demo host backend | FastAPI + PostgreSQL 17 (psycopg) | |
| Tests | Vitest (SDK), pytest (services), Playwright (browser), a labeled model eval | |
| Ops | Docker Compose, nginx gateway, optional OpenTelemetry | |

## 4. Code walkthrough: where it starts and what calls what

Follow one message from the chat box to the form:

| # | What happens | File |
|---|---|---|
| 1 | Your app calls `mountAssistant({ root, container, apiBase })` once, when the form is on screen. | [`packages/ui-assistant/src/index.ts`](../packages/ui-assistant/src/index.ts) |
| 2 | The person types in the panel (a Web Component in its own shadow DOM). | [`panel.ts`](../packages/ui-assistant/src/panel.ts) |
| 3 | The SDK reads the visible fields: label (from `<label for>`, `aria-label`, `<legend>`, table headers), type, value, options, required, limits. Sensitive, hidden, file and manual-only fields are left out. | [`registry.ts`](../packages/ui-assistant/src/registry.ts), [`dom.ts`](../packages/ui-assistant/src/dom.ts) |
| 4 | It posts the message and that snapshot to `POST /assistant-api/v1/turn`. | [`client.ts`](../packages/ui-assistant/src/client.ts) → [`services/assistant/app/main.py`](../services/assistant/app/main.py) |
| 5 | **interpret**: the model turns the words into candidate facts (`State = West Bengal`). | [`graph.py`](../services/assistant/app/graph.py) → [`llm.py`](../services/assistant/app/llm.py) |
| 6 | **plan**: deterministic code matches each fact to a live field and checks it: the value must be in the person's message, a real option id, within min/max, the right unit; an existing value is not replaced without asking. Output: a few typed actions, or one question. | [`planner.py`](../services/assistant/app/planner.py), [`matching.py`](../services/assistant/app/matching.py) |
| 7 | The SDK applies each action through the control's adapter, the way a person would (native setter + `input`/`change`, or the combobox's own search), then reads the value back. | [`executor.ts`](../packages/ui-assistant/src/executor.ts), [`adapters/`](../packages/ui-assistant/src/adapters) |
| 8 | It posts the results with a fresh snapshot (`/turns/{id}/result`). The service plans the next step: after State, District's options have loaded, so District is next. | [`graph.py`](../services/assistant/app/graph.py) (`reconcile`) |
| 9 | When nothing is left to do, the panel shows what was filled, what is still needed, and asks the person to review and press the form's own Submit. | [`panel.ts`](../packages/ui-assistant/src/panel.ts) |

Contracts on both sides: [`types.ts`](../packages/ui-assistant/src/types.ts) and
[`contracts.py`](../services/assistant/app/contracts.py) (Pydantic, `extra=forbid`, size-bounded).

## 5. Integration steps

### Step 1: Run the assistant service

```bash
cd services/assistant
python3 -m venv .venv && .venv/bin/pip install -r requirements.lock
# .env (repository root or services/assistant): pick a model, see section 6
.venv/bin/uvicorn app.main:app --port 8100
curl localhost:8100/health/ready      # reports the model, lookup and tracing status
```

In production run it behind your gateway on the **same origin** as the app (`/assistant-api/` → the service), with
`APP_ENV=production` and `AUTH_MODE=proxy` (your authenticating proxy sets `X-Authenticated-User` and
`X-Authenticated-Tenant`; strip them from browser requests). Sessions are in memory: one replica for now.

### Step 2: Add the SDK to the app

The SDK is a workspace package (`packages/ui-assistant`). Until it is published to your registry, build it and add
it as a file dependency:

```bash
npm run build -w @form-assistant/ui                 # → packages/ui-assistant/dist/
npm install ../AI-form-POC/packages/ui-assistant    # from your app
```

Proxy `/assistant-api` to the service in development (Vite `server.proxy`, Angular `proxy.conf.json`).

### Step 3: Mount it beside your form

Give the page a column for the panel, then mount once on the form element.

**React** (as in [`apps/react-overview/src/App.tsx`](../apps/react-overview/src/App.tsx)):

```tsx
import { mountAssistant } from "@form-assistant/ui";

const formRef = useRef<HTMLFormElement>(null);
const dockRef = useRef<HTMLElement>(null);

useEffect(() => {
  const assistant = mountAssistant({
    root: formRef.current!,          // only this form is visible to the assistant
    container: dockRef.current!,     // docked column: never covers the form
    apiBase: "/assistant-api/v1",
    heading: "Tender assistant",
    suggestions: ["Open tender, civil works, in West Bengal"],
  });
  return () => assistant.destroy();
}, []);

return (
  <div className="workspace">
    <main><form ref={formRef}>…your existing fields…</form></main>
    <aside className="dock" ref={dockRef} aria-label="Assistant" />
  </div>
);
```

**Angular** (as in [`apps/angular-technical/src/app/app.component.ts`](../apps/angular-technical/src/app/app.component.ts)):

```ts
readonly formEl = viewChild.required<ElementRef<HTMLFormElement>>("formEl");
readonly dock = viewChild.required<ElementRef<HTMLElement>>("dock");
private assistant?: AssistantHandle;

ngAfterViewInit() {
  this.assistant = mountAssistant({
    root: this.formEl().nativeElement,
    container: this.dock().nativeElement,
    apiBase: "/assistant-api/v1",
    grids: [{ label: "Equipment", root: () => this.equipmentBody().nativeElement, addRow: () => this.addEquipmentRow() }],
  });
}
ngOnDestroy() { this.assistant?.destroy(); }
```

```html
<div class="workspace">
  <main><form #formEl [formGroup]="form">…</form></main>
  <aside #dock class="dock" aria-label="Assistant"></aside>
</div>
```

Layout CSS (from [`packages/demo-theme/theme.css`](../packages/demo-theme/theme.css)):

```css
.workspace { display: grid; grid-template-columns: minmax(0, 1fr) 420px; gap: 28px; align-items: start; }
.dock { position: sticky; top: 76px; height: calc(100vh - 96px); }
@media (max-width: 1100px) { .workspace { grid-template-columns: 1fr; } .dock { position: static; height: 640px; } }
```

Leave out `container` to get a floating launcher button instead.

### Step 4: Check what the assistant sees

In the browser console: `assistant.scan()` returns the exact field list the service receives. Fix in your own markup:

- every control has a visible label (`<label for>`, `aria-label`, `aria-labelledby`, `<legend>` or a table header);
- required fields have `required` or `aria-required="true"`;
- radio groups and checkbox groups sit in a `<fieldset>` with a `<legend>`.

Controls with only a placeholder are reported as low confidence.

### Step 5: Mark what the assistant must not touch

```html
<div data-assistant="manual-only">  … attestation, signature, file upload …  </div>
<div data-assistant-ignore>         … widgets it should not even see …       </div>
```

Passwords, OTPs, hidden inputs, file inputs and banking-like fields are excluded automatically.

### Step 6: Search fields, dynamic dropdowns and grids

| Control | What works out of the box | What to add |
|---|---|---|
| Native `select` / `input` / `textarea`, radio and checkbox groups | Everything: values go in through the native setter and `input`/`change`, which React, Angular (`ControlValueAccessor`) and Vue (`v-model`) all listen to. | Nothing. |
| **Dynamic dropdown** (options loaded from an API, or dependent on a parent) | The assistant sets the parent first, waits for the host to load the child's options, re-reads the form, then picks from the real options. | Nothing. |
| **Remote search** (autocomplete) | Widgets that follow the WAI-ARIA combobox pattern: `input[role=combobox][aria-controls]`, the chosen id in `data-value`, `aria-busy` while loading, results as `[role=option][data-value]`. | Optional `data-lookup="<source>"` on the input for server-side hints. A different widget library: one adapter for that widget family (below). |
| **Editable grid** | Cells are matched by row and column header; rows need a stable `data-row-key`. | Register the grid's own add-row handler in `grids`. Rows are only added when the person asks. |

A widget that doesn't follow those patterns gets **one adapter per widget family** (never one per field):

```ts
import { mountAssistant, defaultAdapters, type ControlAdapter } from "@form-assistant/ui";

const myDatePicker: ControlAdapter = {
  name: "acme-date-picker",
  supports: (el) => el.matches("acme-date-picker input"),
  describe: (el) => ({ kind: "date", value: (el as HTMLInputElement).value || null, capabilities: ["set"] }),
  read: async (el) => ({ value: (el as HTMLInputElement).value || null }),
  set: async (el, value) => { /* call the widget's public API */ },
};
mountAssistant({ root, container, apiBase, adapters: [myDatePicker, ...defaultAdapters] });
```

### Step 7: Prove it in CI

Copy the pattern in [`tests/e2e/specs/baselines.spec.ts`](../tests/e2e/specs/baselines.spec.ts): fill the form by hand
and submit, fill it again through the assistant and submit, and assert that **the two stored payloads are equal** and
that the assistant made **zero submissions**. Add a release-drift test (rename, remove and add a field) to catch label
changes.

## 6. Models: Ollama now, Azure OpenAI later

Only configuration changes. Set these in `.env` (repository root) or the service's environment:

**Local Ollama (default)**

```env
LLM_MODEL=ollama_chat/qwen3:14b        # any tag `ollama list` shows
LLM_BASE_URL=http://127.0.0.1:11434
LLM_REASONING_EFFORT=none              # thinking models (qwen3): answer directly, much faster
LLM_TIMEOUT_SECONDS=150
```

**Azure OpenAI**

```env
LLM_MODEL=azure/<your-deployment-name>
LLM_BASE_URL=                          # empty: the Azure endpoint comes from AZURE_API_BASE
AZURE_API_BASE=https://<resource>.openai.azure.com
AZURE_API_KEY=<from Key Vault or the secret manager>
AZURE_API_VERSION=<API version your deployment supports>
LLM_REASONING_EFFORT=                  # empty for GPT-4o-class; low|medium|high for reasoning deployments
LLM_TIMEOUT_SECONDS=60
```

Restart the service and check `curl localhost:8100/health/ready`. What makes this portable:

- one call path (`litellm.acompletion`) for every provider;
- structured JSON output is tried first and falls back to JSON mode if a provider refuses it, with Pydantic validation either way;
- parameters a model doesn't support (such as `reasoning_effort`) are dropped instead of failing the call;
- there is no silent fallback to the cloud.

The opt-in smoke test `AZURE_TEST_MODEL=azure/<deployment> pytest tests/test_providers.py` checks a deployment.
Before sending real data to a cloud model, get data-handling approval: the person's message and the field list
(labels, options, current values) go to the provider.

**Choosing a local model on a 24 GB Mac:** a model must fit in GPU memory. `qwen3.8:27b` (18 GB) spills onto the CPU
and took more than 5 minutes per message; `qwen3:14b` (about 9 GB) and `llama3:latest` (8B) fit. Measure any model
with the labeled suite: `cd services/assistant && .venv/bin/python -m evals.run --model ollama_chat/<tag>`.

## 7. Configuration reference

| Variable | Default | Purpose |
|---|---|---|
| `LLM_MODEL` | `ollama_chat/llama3:latest` | Model, as a LiteLLM id. `mock` = scripted test model (local/test only). |
| `LLM_BASE_URL` | empty | Ollama URL; empty for cloud providers. |
| `LLM_TIMEOUT_SECONDS` | 120 | One model call. Keep under the browser's 180 s. |
| `LLM_REASONING_EFFORT` | empty | `none` for local thinking models; `low/medium/high` for reasoning deployments. |
| `APP_ENV` | `local` | `production` refuses mock model and development auth. |
| `AUTH_MODE` | `development` | `proxy` in production (identity headers from your gateway). |
| `SESSION_TTL_MINUTES`, `MAX_STEPS`, `RATE_LIMIT_TURNS_PER_MINUTE` | 30, 12, 30 | Bounds. |
| `LOOKUP_PROVIDER` | `none` | `host` or `mcp` for optional search hints. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | Enables tracing (with the `otel` extra installed). |

## 8. Checklist before a pilot

- [ ] `assistant.scan()` shows every field you expect, with high-confidence labels.
- [ ] Manual-only parts are marked; sensitive fields don't appear in the scan.
- [ ] The assisted payload equals the manual payload in an automated test.
- [ ] `AUTH_MODE=proxy`, `APP_ENV=production`, HTTPS, same-origin routing.
- [ ] Model chosen and measured with the eval suite; cloud use approved for the data involved.
- [ ] One replica (in-memory sessions), or a shared session store added.
