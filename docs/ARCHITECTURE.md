# The POC explained: architecture and what was built

This document explains, in plain terms, what this proof of concept (POC) is, how it works, why it is designed this
way, and what has been built and verified. For integrating it into another application, see
[INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md); for running it, see the [README](../README.md).

---

## 1. What it is, in one paragraph

Enterprise forms such as tender forms are long and fiddly: dropdowns that depend on other dropdowns, searches in
large directories, fields that only appear after an earlier answer, and editable tables. This POC adds a **chat
assistant beside an existing form**. The person types what they want in plain words, for example *"Open tender,
civil works, in West Bengal, North 24 Parganas, delivery in 30 days"*. The assistant fills the form's **own** fields
the way a person would, asks when something is missing or ambiguous, and leaves the final **Submit** to the person.
The form, its validation and its backend are not changed.

## 2. What you see in the demo

```
┌──────────────────────── Tender Desk (the existing app) ───────────────────────────────────┐
│ Tender overview                                     │  Tender assistant                     │
│ [Static list] [Dynamic · API] [Remote search] …    │  Try saying:                          │
│                                                     │  ┌───────────────────────────────┐   │
│ 1 TENDER                                            │  │ Open tender, civil works, …    │   │
│   Tender reference  [Remote search]   [__________]  │  └───────────────────────────────┘   │
│   Procurement mode  [Static list]     [Open     v]  │  You: Open tender, civil works …     │
│ 2 BIDDER                                            │  Assistant: I filled in Procurement  │
│   Bidder organization [Remote search] [__________]  │  mode, Work category, State,         │
│ 3 LOCATION                                          │  District and Delivery duration.     │
│   State [Dynamic · API]   District [Depends on …]   │  Still needed: Project title, …      │
│                                                     │  [ Describe what to fill in…  ] Send │
│ ─────────────── Review the details, then submit.  [Submit tender] ───────────────────────  │
└─────────────────────────────────────────────────────┴──────────────────────────────────────┘
```

- **Form on the left, assistant docked on the right.** The chat never covers the form or its Submit button.
- Every field carries a tag showing how it gets its data:

  | Tag | Meaning |
  |---|---|
  | Static list | options fixed in the page |
  | Dynamic · API | options loaded from the backend |
  | Depends on parent | options reload when another field changes, such as District after State |
  | Remote search | autocomplete over a large directory |
  | Conditional | appears only after another answer |
  | Read-only | computed by the form |
  | Manual only | the assistant must never touch it |

- Three forms, each built independently in a different framework:
  - **Tender overview** in React
  - **Technical bid** in Angular
  - **Commercial bid** in Vue
  - plus a "release B" of the React and Vue forms, with renamed, removed and added fields, to prove nothing is hard-coded

## 3. Architecture

```mermaid
flowchart LR
  subgraph Browser["Browser: the existing app"]
    Form["Existing form<br/>(React / Angular / Vue)<br/>own fields, validation, Submit"]
    SDK["Assistant SDK<br/>@form-assistant/ui<br/>reads fields, shows chat,<br/>applies actions"]
    SDK -- "fills fields through the<br/>form's own events" --> Form
  end

  subgraph Backend["Your backend network"]
    Service["Assistant service<br/>FastAPI + LangGraph<br/>plans small, checked actions"]
    HostAPI["Existing host API<br/>lookups, validation,<br/>manual submission"]
    MCP["Optional MCP lookup<br/>(read-only)"]
  end

  LLM["Language model via LiteLLM<br/>Ollama today (qwen3:14b)<br/>Azure OpenAI by configuration"]

  SDK -- "message + list of visible fields" --> Service
  Service -- "typed actions or a question" --> SDK
  Service -- "extract values from the words" --> LLM
  Form -- "its own lookups and Submit" --> HostAPI
  Service -. "optional search hints" .-> MCP
  MCP -.-> HostAPI
```

There are three parts. Everything else already exists in the host application.

| Part | Code | Job |
|---|---|---|
| **Assistant SDK** | [`packages/ui-assistant`](../packages/ui-assistant/src) | A TypeScript library the app mounts on its form. It reads the visible fields, shows the chat panel, applies the assistant's actions through each field's normal events, and reads the values back to confirm them. |
| **Assistant service** | [`services/assistant`](../services/assistant/app) | A Python service (FastAPI + LangGraph). It sends the person's words to the model to pull out values, then **deterministic code** checks every value against the real form and decides the next small step. |
| **Language model** | via [LiteLLM](https://docs.litellm.ai) | Only extracts what the person said ("State = West Bengal"). Local Ollama today; Azure OpenAI, Bedrock or OpenAI are a configuration change. |

Supporting parts built for the POC:

| Part | Code | Job |
|---|---|---|
| Demo host apps | [`apps/react-overview`](../apps/react-overview), [`apps/angular-technical`](../apps/angular-technical), [`apps/vue-commercial`](../apps/vue-commercial) | The "existing" forms, built as if the assistant did not exist. |
| Demo host API | [`services/host-api`](../services/host-api) | The "existing" backend: synthetic master data, searches, server-side validation, stores submissions (PostgreSQL). |
| MCP lookup | [`services/mcp-lookup`](../services/mcp-lookup) | Optional read-only Model Context Protocol server over the same master data. |
| Gateway | [`infra/gateway`](../infra/gateway), [`infra/nginx`](../infra/nginx) | Serves the apps and routes `/assistant-api` and `/host-api` on one origin. |

## 4. How one message flows

```mermaid
sequenceDiagram
  actor P as Person
  participant SDK as Assistant SDK (browser)
  participant S as Assistant service
  participant M as Model (Ollama / Azure)
  participant F as Existing form

  P->>SDK: "Open tender, civil works, West Bengal, North 24 Parganas"
  SDK->>F: read visible fields (label, type, value, options)
  SDK->>S: message + field list
  S->>M: what values did the person state?
  M-->>S: Procurement mode = Open, State = West Bengal, District = North 24 Parganas, ...
  Note over S: Code checks each value:<br/>said in the message? a real option?<br/>in range? right unit? would it overwrite?
  S-->>SDK: actions: select "Open", select "WB" (State first)
  SDK->>F: apply through the form's own events, read back
  Note over F: State changed, so District's options load
  SDK->>S: results + fresh field list
  S-->>SDK: action: select "N24P" in District
  SDK->>F: apply, read back
  SDK->>S: results + fresh field list
  S-->>SDK: done: filled X, still needed Y
  SDK-->>P: shows what was filled and what is still needed
  P->>F: reviews and presses Submit (the assistant never does)
```

Step by step, with the code that does it:

1. **Read the form.** The SDK lists each visible field: label, type, current value, options, required, limits. It never sends HTML. Passwords, hidden, file and "manual only" fields are left out. Code: [`registry.ts`](../packages/ui-assistant/src/registry.ts).
2. **Understand.** The service asks the model to turn the words into candidate facts. Code: [`llm.py`](../services/assistant/app/llm.py).
3. **Check.** Code decides what is valid. Code: [`planner.py`](../services/assistant/app/planner.py), [`matching.py`](../services/assistant/app/matching.py). Each value:
   - must appear in the person's message;
   - must be a real option id;
   - must be within min/max and in the right unit;
   - must not replace an existing value without asking.
4. **Apply.** Values go in through each field's normal events, the same ones a person triggers, and each value is read back. Code: [`executor.ts`](../packages/ui-assistant/src/executor.ts), [`adapters/`](../packages/ui-assistant/src/adapters).
5. **Follow the form.** The service plans the next step from a fresh field list: District after State, partner fields after "joint venture = yes". Code: [`graph.py`](../services/assistant/app/graph.py).
6. **Hand over.** The panel shows what was filled, what is still needed, or one clear question. The person presses Submit. Code: [`panel.ts`](../packages/ui-assistant/src/panel.ts).

## 5. Key design decisions

| Decision | Why |
|---|---|
| **No copy of the form anywhere.** The assistant reads the live page every turn. | Forms change with every release. A renamed, removed or added field needs no change in the assistant; a value that no longer has a field becomes a question. The "release B" forms prove this. |
| **The model proposes, code decides.** | Language models invent plausible values. Code checks every value against the real form and the person's own words, so an invented value never reaches the form. |
| **Values go in through the form's own events.** | The app's state, validation and business rules stay in charge, exactly as when a person types. The submitted payload is identical either way, and a test proves it. |
| **The person presses Submit.** | Accountability stays with the person; the assistant has no way to submit, save, sign or publish. |
| **Chat docked beside the form.** | The person sees the whole form and can correct anything while chatting. |
| **One model interface (LiteLLM).** | Ollama for local development and private data; Azure OpenAI later by configuration, with no code change. |
| **Optional, read-only MCP.** | Shared master-data lookups can be governed centrally, but the form's own search widget still decides. Off by default. |

## 6. Guardrails

- The assistant **never submits**, saves, signs or publishes. Only six action types exist (set a value, select an option, select several, search, choose a search result, add a table row on request). None can click a button.
- **Only real option ids**, taken from the live form or from the widget's own search results.
- **Values the person did not say are dropped** (value grounding). Example from testing: a small model invented "Compliance status = Compliant" from a product name; it is dropped.
- It **asks** before replacing a value already in the form, and when something is ambiguous:
  - two bidders with similar names;
  - "05/02/2027", which could be 5 February or 2 May;
  - "15 years" for a field measured in months.
- **Table rows are added only when the person asks**, through the form's own "add row" function.
- **No HTML, selectors, URLs or scripts** cross between the browser and the service in either direction.
- The person's **own edits win**: if they change a field while the assistant works, the assistant's pending actions are refused and re-planned.
- Logs hold counts, timings and ids, never the person's messages or field values.

## 7. What was built (against the v3 blueprint)

| Blueprint phase | Status | What exists |
|---|---|---|
| 1. Host fixtures | Done | Three independent forms (React, Angular, Vue) with static lists, dynamic and dependent dropdowns, remote searches, conditional fields and editable tables; a host API with searches, latency and failure fixtures, server-side validation and manual submission. |
| 2. SDK discovery | Done | Runtime discovery from labels, ARIA, legends and table headers; opaque per-snapshot references and revision tracking; sensitive and manual-only fields excluded. |
| 3. Framework bridges | Done | One SDK bundle in all three frameworks, through native events plus reusable adapters (radio and checkbox groups, WAI-ARIA search widget, grid registration). No framework internals. |
| 4. Agent | Done | FastAPI + LangGraph service; strict Pydantic contracts; mock model for tests and Ollama for real use; reconciliation of what really happened in the browser. |
| 5. Complex behaviour | Done | Cascades in order, search and disambiguation, conflict confirmation, missing-field prompts, grid rows, host-computed totals. |
| 6. Portability | Done for Ollama | Release-B forms run against the same, unchanged SDK and service. Azure OpenAI, Bedrock and OpenAI are configured and documented but **not tested** (no keys available). |
| 7. Optional MCP | Done | Read-only MCP server (5 data tools), direct-host and MCP lookup providers; the browser suite passes in all three lookup modes. |
| 8. Hardening | Mostly done | Tests, Docker Compose files, security controls, optional tracing, documentation. **Docker Compose has not been run** (no Docker on the development machine). |

Added in the latest round of work:

- **UI**
  - the chat docked beside the form, with one-click example prompts
  - a refreshed visual design with field-type tags
  - a fix for the Angular page, which was showing no styling at all
- **Model**
  - `qwen3:14b` as the recommended local model, with a `LLM_REASONING_EFFORT` setting (thinking off locally, compatible with Azure reasoning deployments)
  - no retries on timeouts
  - clearer timeout messages in the browser
- **Accuracy and safety**
  - value grounding, which drops values the person never said
  - unit checks and ambiguous-date checks
  - read-only MCP lookup hints that the widget must confirm
- **Measurement and documentation**
  - a 34-case labeled model evaluation
  - this document, the integration guide and a presentation deck

## 8. Evidence

| Check | Result |
|---|---|
| Browser tests (Playwright), real browsers on all three forms | 16 scenarios, all passing, in each of the three lookup modes (widget only, direct host lookup, MCP) |
| Assisted vs manual entry | The stored payload is identical on all three forms |
| Assistant submissions | Zero, in every test |
| Unit tests | 57: 28 for the assistant service, 11 for the MCP service, 6 for the host API, 12 for the browser SDK |
| Labeled evaluation, perfect extraction | 34 of 34 cases correct: the checks and planning are right when the model is right |
| Labeled evaluation, `qwen3:14b` (recommended local model) | **97.8% precision** (target 95%), 90% recall, 100% clarification accuracy, 0 unsafe changes, 29 of 34 cases fully correct; 8 s typical and 22 s slowest (p95) per message |
| Labeled evaluation, `llama3` 8B | 73% precision, measured before the value-grounding check existed |
| Details | [README results table](../README.md#model-evaluation) and [`services/assistant/evals/results/`](../services/assistant/evals/results) |

## 9. What is not done yet

- **Cloud models** are configured but not tested (no Azure, Bedrock or OpenAI keys).
- **Docker Compose** is written but has not been run.
- **Sessions are kept in memory**, so the assistant service runs as one instance; a shared store is needed for more.
- **Conditional fields:** values for fields that appear only after an earlier answer are often missed (recall 43% for them): the model reads the message before those fields exist. Next step: read the message again when new fields appear.
- **Local speed:** on the development Mac (24 GB), `qwen3:14b` takes about 8 seconds per message (22 seconds for the slowest 5%; the first message after the model loads takes longer), and larger models do not fit in GPU memory. Azure OpenAI removes this limit.
- **Custom widget libraries** each need one adapter. Closed shadow DOM and cross-origin iframes are out of scope.
- **Hidden requirements.** The assistant only knows what is on screen, so the form's own server-side validation still decides whether a submission is accepted.

## 10. Words used in this project

| Term | Meaning |
|---|---|
| **SDK** | The browser library (`@form-assistant/ui`) the app mounts on its form. |
| **Snapshot** | The list of visible fields the SDK sends: label, type, value, options, limits. No HTML. |
| **Ref** | An opaque short id for a field in one snapshot, such as `f6`, so the service never sees selectors. |
| **Action** | One of six typed instructions from the service, such as "select option WB in field f6". |
| **Adapter** | Code that knows how to read and set one widget family (native inputs, a search widget, a grid). |
| **Value grounding** | The check that a value actually appears in the person's own message. |
| **LangGraph** | The library that runs the service's steps (validate, interpret, lookup, plan, respond). |
| **LiteLLM** | One interface to many model providers (Ollama, Azure OpenAI, Bedrock, OpenAI). |
| **Ollama** | Runs language models locally on the developer's machine. |
| **MCP** | Model Context Protocol: a standard way to expose tools; used here for optional read-only lookups. |
| **Release B** | A changed version of a form (renamed, removed, added fields) used to prove nothing is hard-coded. |
