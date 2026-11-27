# Budget Router — Build Spec

> Hand-off document for the coding agent. Read this whole file before writing code, then build it milestone by milestone (Section 12). Everything here must be **real and working live**: real Muse Ember API calls, real token counts, real costs, real benchmark datasets. **No dummy, seed, mock or placeholder data anywhere in the running app.**

---

## 0. Context

- **Event:** Meta Muse Ember Hackathon (Cerebral Valley). Solo, virtual.
- **Deadline:** Submissions due **Dec 2, 2026, 9:00 PM ET**. Judging Dec 3–6.
- **Hard rules:**
  - Every project runs on **Muse Ember through the Meta Model API**.
  - The entire budget is **$10 in Meta Model API credits**. The app must never be able to overspend it.
- **Pitch (from the application):** "Budget Router is a drop-in proxy for indie developers and small teams. It sends every LLM request to Muse Ember by default and only escalates to a larger model when Ember's self-check fails, with a live dashboard showing dollars saved per request. Small teams overpay by sending everything to big models, and this shows how far a $10 budget can actually go."

### The problem it solves
Small teams send every request to an expensive frontier model "to be safe", even though most requests (summaries, JSON extraction, short replies, small code fixes) are easy enough for a small model. Budget Router makes "cheapest model that can do the job" the default, protects quality with automatic checks, and proves the savings with real numbers.

---

## 1. Non-negotiables for the agent

1. **No fake data.** No seed scripts, no fixture data in the UI, no hard-coded example numbers, no "demo mode" with made-up stats. Empty states are shown when there is no data yet.
   - Unit tests may stub the upstream HTTP client. The running app and dashboard may not.
2. **Verify before you assume.** Before writing the upstream client:
   - Call `GET {META_BASE_URL}/models` with the real key and confirm the exact model IDs (expected: `muse-ember-1.0`; escalation target is a larger Muse model such as Muse Spark 1.3; use whatever ID the API actually returns).
   - Read Meta's Model API docs and pricing page.
   - Record model IDs and per-million-token prices in `config/pricing.yaml`, with the source URL and the date checked. **Never invent a price.** The server must refuse to start if a configured model has no price entry.
3. **Budget safety is a feature, not an afterthought.** Every upstream call goes through the budget guard (Section 6.6), including during development and benchmarks.
4. **Font is Inter** everywhere in the UI (Section 8.1).
5. Keep the upstream API key server-side only. Never send it to the browser, never log it.
6. Commit after each milestone with a clear message. Keep `README.md` current.

---

## 2. Architecture

```
            ┌──────────────────────────────────────────────────────────────┐
            │                    Budget Router (FastAPI)                   │
 Client ───▶│ /v1/chat/completions                                         │
 (OpenAI    │   │                                                          │
  SDK, just │   ├─▶ Auth (router key) ─▶ Budget guard (pre-flight)         │
  change    │   ├─▶ Exact-match cache ──hit──▶ return ($0)                 │
  base_url) │   ├─▶ Ember call (muse-ember-1.0)                            │
            │   ├─▶ Checks: deterministic validators → (optional) self-grade│
            │   │        pass ──▶ return Ember answer                      │
            │   │        fail ──▶ Escalation call (larger Muse model)      │
            │   ├─▶ Cost ledger (SQLite): actual vs. counterfactual cost   │
            │   └─▶ Event bus ──SSE──▶ Dashboard (live)                    │
            │                                                              │
            │ /admin/api/*  (stats, requests, benchmarks, SSE stream)      │
            │ /             (built React dashboard, static)                │
            └──────────────────────────────────────────────────────────────┘
                                   │
                                   ▼
                   Meta Model API (OpenAI-compatible)
```

### Tech stack
| Layer | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, Uvicorn, `httpx` (async), Pydantic v2 |
| Storage | SQLite (WAL mode) via SQLAlchemy 2.0 + Alembic migrations |
| Validation | `jsonschema` |
| Frontend | Vite + React 18 + TypeScript, Tailwind CSS, Recharts, TanStack Query |
| Font | **Inter** via `@fontsource-variable/inter` (self-hosted, no CDN dependency) |
| Benchmarks | Python CLI (`typer`), Hugging Face `datasets` |
| Tests | `pytest`, `pytest-asyncio`, `respx` (stubs upstream HTTP in unit tests only) |
| Deploy | Single Docker image; Fly.io with a persistent volume for SQLite (Render with a disk is the fallback) |

---

## 3. Repository layout

```
budget-router/
├── SPEC.md                      # this file
├── README.md
├── .env.example
├── Dockerfile
├── fly.toml
├── Makefile
├── config/
│   └── pricing.yaml             # real prices + source URL + date checked
├── server/
│   ├── pyproject.toml
│   ├── alembic/ …
│   ├── app/
│   │   ├── main.py              # app factory, static mount, routers
│   │   ├── settings.py          # pydantic-settings, reads env
│   │   ├── pricing.py           # loads + validates pricing.yaml
│   │   ├── upstream.py          # async client for Meta Model API
│   │   ├── router_engine.py     # the core route/check/escalate pipeline
│   │   ├── checks/
│   │   │   ├── base.py          # CheckResult dataclass
│   │   │   ├── structural.py    # finish_reason, empty, refusal
│   │   │   ├── json_schema.py   # response_format validation
│   │   │   ├── tool_calls.py    # tool argument validation
│   │   │   ├── python_code.py   # ast.parse of fenced python blocks
│   │   │   └── self_grade.py    # Ember grades its own answer
│   │   ├── cache.py
│   │   ├── budget.py            # guard + reservation logic
│   │   ├── ledger.py            # writes request + call rows
│   │   ├── events.py            # in-process pub/sub for SSE
│   │   ├── auth.py
│   │   ├── api/
│   │   │   ├── openai_compat.py # /v1/chat/completions, /v1/models
│   │   │   └── admin.py         # /admin/api/*
│   │   └── db/
│   │       ├── models.py
│   │       └── session.py
│   └── tests/
├── bench/
│   ├── cli.py                   # `python -m bench.cli run …`
│   ├── suites/
│   │   ├── gsm8k.py
│   │   └── humaneval.py
│   ├── sandbox.py               # isolated code execution for HumanEval
│   └── report.py                # writes results to DB + markdown table
├── web/
│   ├── package.json
│   ├── index.html
│   ├── tailwind.config.ts
│   └── src/
│       ├── main.tsx
│       ├── styles.css
│       ├── api.ts
│       ├── pages/ (Overview, Requests, Playground, Benchmarks, Settings)
│       └── components/
└── examples/
    ├── python_openai_sdk.py
    └── node_openai_sdk.ts
```

---

## 4. Configuration

### `.env.example`
```
META_API_KEY=                     # Meta Model API key (server-side only)
META_BASE_URL=https://api.meta.ai/v1   # verify against Meta's docs
EMBER_MODEL=muse-ember-1.0        # verify via GET /models
ESCALATION_MODEL=                 # larger Muse model ID, verify via GET /models
COUNTERFACTUAL_MODEL=             # model used to price "what you'd have paid"; default = ESCALATION_MODEL

BUDGET_LIMIT_USD=10.00            # hard cap across ALL upstream spend
BUDGET_WARN_FRACTION=0.8
DEV_SPEND_LIMIT_USD=2.00          # extra cap while APP_ENV=development

ROUTER_API_KEYS=                  # comma-separated keys clients use (Authorization: Bearer …)
ADMIN_TOKEN=                      # protects /admin and the dashboard
DATABASE_URL=sqlite:////data/router.db
APP_ENV=development
SELF_GRADE_THRESHOLD=0.7
CACHE_TTL_SECONDS=86400
```

### `config/pricing.yaml` (agent fills the real values)
```yaml
checked_at: "YYYY-MM-DD"
source: "https://…meta pricing page…"
currency: USD
models:
  muse-ember-1.0:
    input_per_mtok: <real value>
    cached_input_per_mtok: <real value or null>
    output_per_mtok: <real value>
  <escalation-model-id>:
    input_per_mtok: <real value>
    cached_input_per_mtok: <real value or null>
    output_per_mtok: <real value>
```
Third-party listings at the time of writing put Ember at $0.10 / 1M input and $0.50 / 1M output, but **use Meta's official page as the source of truth**.

### Hackathon rule check
Before enabling escalation, confirm in the Official Rules that calling a larger Muse model through the same Meta Model API is allowed. If it is not, set `ESCALATION_MODEL` to Ember itself and use the **Ember-only escalation strategy**: retry with a stronger prompt (worked reasoning + the failed check's reason fed back), at most 2 retries. The router engine must support both strategies via config: `ESCALATION_STRATEGY=model|ember_retry`.

---

## 5. Public API (OpenAI-compatible)

### `POST /v1/chat/completions`
- Accepts the standard OpenAI Chat Completions body: `messages`, `tools`, `tool_choice`, `response_format` (including `json_schema`), `temperature`, `max_tokens`, `stream`, etc.
- The `model` field from the client is accepted but ignored unless the mode says otherwise. Clients can send `"model": "budget-router"`.
- Auth: `Authorization: Bearer <router key>`.
- Optional request headers:
  | Header | Values | Meaning |
  |---|---|---|
  | `X-Router-Mode` | `auto` (default), `ember_only`, `escalate_only` | `ember_only` and `escalate_only` exist for baselines/benchmarks |
  | `X-Router-Check` | `auto` (default), `json`, `python`, `self_grade`, `none` | Force a check type |
  | `X-Router-Cache` | `on` (default when temperature is 0 or unset), `off` | |
- Response: a standard OpenAI completion object, plus response headers:
  - `X-Router-Route: ember | escalated | cache`
  - `X-Router-Cost-USD`, `X-Router-Counterfactual-USD`, `X-Router-Saved-USD`
  - `X-Router-Check: <check name>:<pass|fail>`
  - `X-Router-Request-Id`
- **Streaming:**
  - When `stream=true` and checks are active, buffer the upstream answer, run the checks, then re-emit the final answer as SSE chunks in OpenAI's `chat.completion.chunk` format.
  - When `X-Router-Check: none`, pass the upstream stream straight through.
  - Document this trade-off in the README.
- Errors use OpenAI's error shape. A blown budget returns `402` with `{"error":{"type":"budget_exceeded",…}}`.

### `GET /v1/models`
Returns `budget-router` plus the real upstream model IDs in use.

---

## 6. Core logic

### 6.1 Pipeline (`router_engine.py`)
```
handle(request):
  req_id = uuid
  budget.preflight(estimate_cost(request, EMBER_MODEL))   # raises 402 if it would exceed
  if cache enabled and hit: record(route="cache", cost=0); return
  ember = upstream.chat(EMBER_MODEL, request)             # real call
  ledger.record_call(req_id, "primary", ember.usage)
  if mode == ember_only: return ember
  result = checks.run(request, ember)                      # Section 6.2
  if result.passed: final = ember; route = "ember"
  else:
      budget.preflight(estimate_cost(request, ESCALATION_MODEL))
      final = escalate(request, ember, result)             # model or ember_retry strategy
      route = "escalated"
  costs = compute_costs(req_id)                            # Section 6.4
  ledger.finish_request(req_id, route, result, costs, latency)
  events.publish(request_summary)
  cache.store(request, final) if cacheable
  return final with X-Router-* headers
```
`escalate_only` mode skips Ember and calls the escalation model directly. It is used as the benchmark baseline.

### 6.2 Checks (cheapest first; stop at the first decisive result)
Each check returns `CheckResult(name, passed: bool, confidence: float|None, reason: str, cost_usd: float)`.

1. **Structural (free):** Fail if any of these hold:
   - `finish_reason == "length"`.
   - The content is empty and there are no tool calls.
   - The content matches refusal patterns ("I can't help", "I'm unable to", etc.) while the request is not a safety-sensitive prompt. Keep the list short and documented.
2. **JSON schema (free):** If `response_format.type == "json_schema"` or `json_object`:
   - Parse the content and validate it with `jsonschema` against the supplied schema.
   - Fail with the validator's error message.
3. **Tool calls (free):** If `tools` were supplied and the answer contains `tool_calls`:
   - Check that each call names a declared tool.
   - Check that its `arguments` parse as JSON and validate against that tool's `parameters` schema.
4. **Python code (free):** If the check is forced to `python`, or the last user message asks for Python code and the answer contains fenced python blocks, run `ast.parse` on each block. Fail on `SyntaxError`. **Never execute code on the server.**
5. **Self-grade (cheap, costs one Ember call):** Only when no deterministic check (2–4) applied, or when forced. Ember receives the original conversation and its own answer and returns structured JSON:
   ```json
   {"pass": true, "confidence": 0.0-1.0, "reason": "short"}
   ```
   Use `response_format` `json_schema` so the result parses reliably. Pass when `pass && confidence >= SELF_GRADE_THRESHOLD`. Its cost is recorded as a `verifier` call and counted in the request's actual cost.

   Self-grade prompt (system):
   > You are a strict reviewer. Judge whether the ASSISTANT ANSWER fully and correctly satisfies the USER REQUEST. Fail it if it is wrong, incomplete, ignores instructions or format, or makes things up. Reply only with JSON: {"pass": boolean, "confidence": number between 0 and 1, "reason": string under 25 words}.

### 6.3 Escalation strategies
- `model` (default): Send the original request unchanged to `ESCALATION_MODEL`. Return its answer. Do not re-check it; record the check that caused escalation.
- `ember_retry`: Resend to Ember with an added system message: "Your previous answer failed a check: <reason>. Think step by step and answer again, following every instruction and format requirement." Re-run the same check. Retry at most 2 times, then return the best attempt and mark it `escalated_unresolved`.

### 6.4 Cost accounting (`pricing.py`, `ledger.py`)
- **Per upstream call:** `cost = prompt_tokens_uncached × in_price + cached_tokens × cached_price + completion_tokens × out_price`, all ÷ 1e6.
  - Use the real `usage` object from the API response.
  - Read cached tokens from `usage.prompt_tokens_details.cached_tokens` if present.
- **Actual request cost** = the sum of all calls for the request (primary + verifier + escalation). Cache hits cost $0.
- **Counterfactual cost** = what the request would have cost on `COUNTERFACTUAL_MODEL` alone.
  - If the request was escalated, use the escalation call's real usage.
  - Otherwise, use Ember's token counts priced at the counterfactual model's rates. Flag this as an estimate (`counterfactual_is_estimate = true`), because tokenizers differ. Show the "estimated" label in the UI.
- **Saved** = counterfactual − actual. It **can be negative** on escalated requests (Ember attempt + verifier + escalation > big model alone). Show negative values honestly in red.

### 6.5 Cache (`cache.py`)
- Key: sha256 of canonical JSON of `{messages, tools, tool_choice, response_format, temperature, max_tokens}`.
- Only cache when temperature is 0 or unset, and `X-Router-Cache` is not `off`.
- Store the final response JSON, the route that produced it, and `created_at`. Respect `CACHE_TTL_SECONDS`.

### 6.6 Budget guard (`budget.py`)
- **Total spent** = SUM of all call costs in the DB (all time). This is the source of truth and survives restarts.
- **Pre-flight estimate:** prompt tokens ≈ `len(json.dumps(messages)) / 4`. Output tokens = `max_tokens` or 1024 if unset. Price at the target model's rates.
- If `spent + reserved + estimate > limit`, reject with 402.
  - `limit` is `BUDGET_LIMIT_USD`, or `min(BUDGET_LIMIT_USD, DEV_SPEND_LIMIT_USD)` in development.
- Hold an in-memory **reservation** for in-flight requests (an asyncio lock around reserve/release) so concurrent requests can't jointly overspend.
- Emit a `budget_warning` event once spend crosses `BUDGET_WARN_FRACTION`.

### 6.7 Upstream client (`upstream.py`)
- `httpx.AsyncClient` with a 60 s timeout, plus retries with jitter on 429/5xx (max 3) that respect `Retry-After`.
- Pass through every OpenAI-compatible field the client sent. Strip router-only headers.
- Log the model, latency, usage and status. **Never log the key or full prompts at INFO level.** Prompts are stored only as a truncated preview (first 300 chars of the last user message) in the DB.

---

## 7. Data model (SQLite)

```
requests
  id TEXT PK, created_at, api_key_hash, mode, route (ember|escalated|escalated_unresolved|cache|error),
  check_name, check_passed BOOL, check_confidence REAL, check_reason TEXT,
  actual_cost_usd REAL, counterfactual_cost_usd REAL, counterfactual_is_estimate BOOL, saved_usd REAL,
  latency_ms INT, prompt_preview TEXT, status_code INT, error TEXT, source (api|playground|benchmark)

calls
  id PK, request_id FK, role (primary|verifier|escalation|retry), model,
  prompt_tokens INT, cached_tokens INT, completion_tokens INT, cost_usd REAL,
  latency_ms INT, upstream_status INT, created_at

cache_entries
  key TEXT PK, response_json TEXT, route TEXT, created_at

benchmark_runs
  id PK, suite, mode (auto|ember_only|escalate_only), n_items, started_at, finished_at,
  accuracy REAL, total_cost_usd REAL, cost_per_correct REAL, escalation_rate REAL, p50_latency_ms INT,
  dataset_revision TEXT, git_sha TEXT

benchmark_items
  id PK, run_id FK, item_id TEXT, request_id FK, correct BOOL, detail TEXT
```
Add indexes on `requests.created_at`, `calls.request_id` and `benchmark_items.run_id`.

---

## 8. Dashboard (React, served at `/`)

Protected by `ADMIN_TOKEN`: a login screen stores it in memory, falls back to `sessionStorage`, and wraps storage access in try/catch. Send it as `Authorization: Bearer` to `/admin/api/*`.

### 8.1 Visual design
- **Font: Inter**, everywhere.
  - Install `@fontsource-variable/inter`, import it in `main.tsx`.
  - Set Tailwind `fontFamily.sans = ['"Inter Variable"', 'Inter', 'system-ui', 'sans-serif']`.
  - Apply `font-feature-settings: "cv11", "ss01"`.
  - Use `tabular-nums` on every number, cost and table column.
- Clean, calm, data-first. Light theme default, with a dark theme toggle.
  - Neutral grays (Tailwind `zinc`), one accent (emerald for savings), red only for negative savings and errors, amber for warnings.
  - 8 px spacing grid, rounded-xl cards, subtle borders instead of heavy shadows.
- Money formatting:
  - Under $0.01: show 6 decimals (`$0.000245`).
  - Otherwise 2–4 decimals.
  - Always show units.
- Every panel has a real **empty state** ("No requests yet. Send one from the Playground or point your OpenAI SDK at this URL."). There are never placeholder numbers.

### 8.2 Pages
1. **Overview** (live)
   - **Budget meter:** spent of $10.00, remaining, % used, warning color past 80%.
   - **KPI tiles:** total saved, savings %, requests, Ember-handled %, escalation rate, cache hit rate, p50 latency, cost per 1k requests.
   - **Chart:** cumulative actual cost vs. cumulative counterfactual cost over time. The area between the lines is the savings.
   - **Route breakdown** (ember / escalated / cache) and **top check failure reasons**.
   - **Live feed:** last 20 requests, new ones appear via SSE with a subtle highlight.
2. **Requests:** a paginated, filterable table (route, check, date range, source).
   - Row click opens a drawer with: prompt preview, every upstream call (model, tokens, cost, latency), check result and reason, and cost math shown line by line.
3. **Playground:** type a prompt and pick a check type and mode, then send it through the real router (`source=playground`).
   - Shows the answer, the route taken, the check verdict, cost, counterfactual and saved, animated step by step (Ember → check → escalate?).
   - This is the main live-demo surface.
4. **Benchmarks:** lists real runs from `benchmark_runs`, with a comparison table and bar charts (accuracy, total cost, cost per correct) across `ember_only`, `escalate_only` and `auto`.
   - Includes a "Copy as Markdown" button for the README.
   - Empty state explains how to run `make bench`.
5. **Settings (read-only):**
   - Models in use, prices with source and date, budget limit, self-grade threshold, escalation strategy.
   - A "copy integration snippet" box showing the OpenAI SDK `base_url` change.

### 8.3 Admin API
- `GET /admin/api/stats?window=all|24h|1h` returns the KPI tiles and budget data.
- `GET /admin/api/timeseries?bucket=minute|hour` returns the cumulative actual vs. counterfactual series.
- `GET /admin/api/requests?…` and `GET /admin/api/requests/{id}`.
- `GET /admin/api/benchmarks` and `GET /admin/api/benchmarks/{id}`.
- `GET /admin/api/config` returns non-secret config and pricing.
- `GET /admin/api/events` is an SSE stream of `request_completed` and `budget_warning` events.
  - Auth is via a `?token=` query param, because EventSource can't set headers. Accept it only on this endpoint.
- `POST /admin/api/playground` takes `{prompt, mode, check}` and runs the real pipeline.

---

## 9. Benchmarks (`bench/`) — real datasets, real calls

The goal is to answer, with measured numbers: **how much quality do you keep, and how much money do you save?**

- **Suites:**
  - **GSM8K** (`openai/gsm8k`, `main` config, `test` split):
    - Take the first N items in dataset order, so the sample is reproducible.
    - Ask for JSON `{"reasoning": string, "answer": number}` using `response_format json_schema`, so the JSON check applies.
    - Mark correct when the number equals the number after `####` in the reference (normalize commas).
  - **HumanEval** (`openai/openai_humaneval`):
    - Prompt the model to complete the function and return one fenced python block. The router's python check applies.
    - Grade by running the provided `test` + `check(entry_point)` in `bench/sandbox.py`: a subprocess in a temp dir with a 10 s timeout, CPU/memory limits (`resource` on Linux/macOS), and no network where possible.
    - Prefer running the sandbox inside Docker (`make bench-docker`). **This runs model-generated code only on the developer's machine, never on the deployed server.**
- **Modes per suite:** `ember_only`, `escalate_only` and `auto`. All requests go through the real router HTTP endpoint with `source=benchmark`, so they are recorded in the same ledger and count against the same budget.
- **CLI:**
  ```
  python -m bench.cli estimate --suite gsm8k --n 100 --modes ember_only,escalate_only,auto
  python -m bench.cli run      --suite gsm8k --n 100 --modes ember_only,escalate_only,auto --max-spend 2.50
  python -m bench.cli report   --format markdown
  ```
  - `estimate` prints the projected cost from the real prices before spending anything.
  - `run` aborts cleanly when `--max-spend` would be exceeded and records partial results honestly.
  - Concurrency is 4 by default.
- **Suggested spend plan for the $10:**
  - About $2 for development.
  - About $6 for benchmarks. Start at N=100 for GSM8K and N=50 for HumanEval, then grow N if the budget allows.
  - About $2 kept in reserve for the live demo and judging period.
- **Report columns:** suite, mode, N, accuracy, total cost, cost per correct answer, escalation rate, p50 latency, % quality retained vs. `escalate_only`, % cost saved vs. `escalate_only`.
  - Report negative or surprising results plainly. Don't hide them.

---

## 10. Security & robustness
- Router keys are compared in constant time. Store only a sha256 hash in `requests.api_key_hash`.
- Rate-limit per router key: 60 req/min in memory, configurable.
- CORS: only the dashboard origin. The `/v1` endpoints don't need browser CORS.
- Validate request size (reject bodies > 1 MB).
- If the DB is unavailable, fail closed: no upstream call without the budget check.
- Handle client disconnects mid-stream without leaking reservations.

---

## 11. Deployment (live)
- **Dockerfile**, multi-stage:
  1. A Node stage builds `web/` → `dist`.
  2. A Python slim stage installs the server and copies `dist` to `server/app/static`.
  3. It runs `alembic upgrade head`, then uvicorn on `:8080`.
- **Fly.io:**
  - `fly launch --no-deploy`.
  - `fly volumes create data --size 1`, mounted at `/data`.
  - `fly secrets set META_API_KEY=… ROUTER_API_KEYS=… ADMIN_TOKEN=…`.
  - `fly deploy`.
  - `GET /healthz` returns DB status and budget remaining, and is used as the Fly health check.
- **Fallback:** Render web service + persistent disk at `/data`.
- After deploying, run `examples/python_openai_sdk.py` against the live URL and confirm the request shows up on the live dashboard.

### `examples/python_openai_sdk.py`
```python
from openai import OpenAI
client = OpenAI(base_url="https://<your-app>.fly.dev/v1", api_key="<router key>")
r = client.chat.completions.with_raw_response.create(
    model="budget-router",
    messages=[{"role": "user", "content": "Summarize in one sentence: <real text>"}],
)
print(r.headers.get("x-router-route"), r.headers.get("x-router-saved-usd"))
print(r.parse().choices[0].message.content)
```

---

## 12. Milestones (build in this order; each ends green and committed)

| # | Target date | Milestone | Done when |
|---|---|---|---|
| M0 | Nov 26 | **Verify upstream.** Call `/models`, confirm IDs, fill `pricing.yaml` from Meta's official page, confirm the escalation rule in Official Rules. | A real Ember completion is printed from a script; pricing has a source + date. |
| M1 | Nov 27 | **Pass-through proxy.** `/v1/chat/completions` (non-stream + stream) → Ember, auth, ledger rows, cost from real usage, budget guard. | The OpenAI SDK example works locally; the DB shows real tokens and cost; a 402 is triggered by setting the limit to $0.0001 in a test. |
| M2 | Nov 28 | **Checks + escalation.** All checks in 6.2, both escalation strategies, `X-Router-*` headers, counterfactual + saved. | Unit tests per check (stubbed upstream); a manual live test where an invalid-JSON case escalates. |
| M3 | Nov 29 | **Cache + SSE events + admin API.** | Repeat a temp-0 request and get `route=cache`, cost $0; the SSE stream shows events. |
| M4 | Nov 30 | **Dashboard** (all pages, Inter, empty states, live feed, playground). | A Playground request appears on Overview in real time; no hard-coded numbers anywhere (grep for them). |
| M5 | Dec 1 | **Benchmarks** run for real across 3 modes; results on the Benchmarks page and in the README. | `report` prints a real table; spend stays inside the plan. |
| M6 | Dec 1 | **Deploy live** on Fly.io with a volume; smoke test via the SDK against the live URL. | The live URL works end to end; `/healthz` is green. |
| M7 | Dec 2 (by 6 PM ET) | **Polish + submit.** README (problem, architecture diagram, how to integrate, benchmark table, cost of building it, limitations), a 2–3 min demo video script, final spend report. | Submitted before 9 PM ET with headroom. |

---

## 13. Testing
- `server/tests/`:
  - Pricing math (incl. cached tokens).
  - Budget guard (incl. concurrent reservations).
  - Each check (pass + fail).
  - The pipeline routes for every mode.
  - Cache keying.
  - Streaming re-emit format.
  - 402 path.
  - Upstream is stubbed with `respx` in these unit tests only.
- `make smoke`: one **real** call through the running server (costs about a fraction of a cent) that asserts headers and ledger rows.
- `make check`: ruff + mypy + pytest + `tsc --noEmit` + eslint.

---

## 14. README must include
1. The problem and the one-line pitch.
2. The architecture diagram (from Section 2).
3. Two-line integration (change `base_url`, use a router key).
4. How routing and checks work, and their honest limitations:
   - Self-grade is the same model grading itself.
   - The counterfactual is an estimate for non-escalated requests.
   - Streaming with checks is buffered.
5. The real benchmark table + the date run.
6. **What it cost to build:** total real spend from the ledger, broken down by dev / benchmark / demo.
7. Local setup, deploy steps, env vars.

---

## 15. Demo video outline (2–3 min)
1. **(15 s) The problem:** "Small teams pay big-model prices for small-model work."
2. **(30 s)** Change one line in an OpenAI SDK script, run it, and show the request landing live on the dashboard with "saved $X".
3. **(45 s) Playground:**
   - An easy prompt stays on Ember.
   - A JSON prompt with a strict schema fails Ember's check, escalates, and the route animation shows it.
4. **(45 s) Benchmarks:** the quality retained vs. cost saved table.
5. **(15 s) The budget meter:** "Built, benchmarked and demoed for $X of the $10."
