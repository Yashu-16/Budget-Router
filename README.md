# Budget Router

**A drop-in, OpenAI-compatible proxy that answers with the cheapest model that can do the job.** Every request goes to Meta's **Muse Ember** first ($0.10 / $0.50 per 1M tokens). It escalates to **Muse Spark 1.3** ($1.25 / $4.25) only when Ember's answer fails a check. A live dashboard shows what each request actually cost, what it would have cost on the big model, and the difference.

Small teams often send everything to a frontier model "to be safe", even though most traffic (summaries, JSON extraction, short replies, small code fixes) is easy work. Budget Router makes the small model the default, protects quality with automatic checks, and proves the savings with real numbers. A hard budget cap means it can never overspend.

> **Status:** server, checks, escalation, cache, admin API, dashboard, benchmark harness and deploy config are built and tested (M0 to M6 code). The live path is verified up to the Meta API, but the upstream account still has `billing_not_configured`. Real completions, benchmark runs and the Fly deploy are pending billing. **Every number on the dashboard comes from real API usage. There is no seed or demo data, so an empty database shows empty states.**

## Architecture

```
            ┌──────────────────────────────────────────────────────────────┐
            │                    Budget Router (FastAPI)                   │
 Client ───▶│ /v1/chat/completions                                         │
 (OpenAI    │   ├─▶ Auth (router key) ─▶ Exact-match cache ──hit──▶ $0     │
  SDK, just │   ├─▶ Budget guard (pre-flight reservation, fails closed)    │
  change    │   ├─▶ Ember call (muse-ember-1.0)                            │
  base_url) │   ├─▶ Checks: structural → JSON schema / tool args / python  │
            │   │           → (only if none applied) Ember self-grade      │
            │   │        pass ──▶ return Ember answer                      │
            │   │        fail ──▶ escalate (muse-spark-1.3, or Ember retry)│
            │   ├─▶ Ledger (SQLite): every call's real usage and cost      │
            │   └─▶ Event bus ──SSE──▶ Dashboard (live)                    │
            │ /admin/api/*  stats · timeseries · requests · playground ·   │
            │               benchmarks · config · events (SSE)             │
            │ /             built React dashboard                          │
            └──────────────────────────────────────────────────────────────┘
                                   │
                                   ▼
                    Meta Model API  https://api.meta.ai/v1
```

**Stack:** Python 3.12, FastAPI, httpx, SQLAlchemy 2 + Alembic on SQLite (WAL), jsonschema. Vite, React 18, TypeScript, Tailwind, Recharts, TanStack Query, and Inter (self-hosted).

## Integrate in two lines

```python
from openai import OpenAI
client = OpenAI(base_url="https://<your-router>/v1", api_key="<router key>")  # was api.openai.com

r = client.chat.completions.with_raw_response.create(
    model="budget-router", messages=[{"role": "user", "content": "Summarize: ..."}])
print(r.headers["x-router-route"], r.headers["x-router-saved-usd"])
```

Every response carries `X-Router-Route` (`ember`, `escalated`, `escalated_unresolved` or `cache`), `X-Router-Check` (`name:pass|fail`), `X-Router-Cost-USD`, `X-Router-Counterfactual-USD`, `X-Router-Saved-USD` and `X-Router-Request-Id`. Optional request headers: `X-Router-Mode` (`auto`, `ember_only` or `escalate_only`), `X-Router-Check` (`auto`, `json`, `python`, `self_grade` or `none`) and `X-Router-Cache: off`. See [examples/](examples/).

## How routing works

1. **Cache.** An exact-match cache applies when temperature is 0 or unset. The key covers every answer-shaping field plus the router mode and check, so a baseline run can never be served an `auto` answer. A hit costs $0.
2. **Ember first**, through the budget guard.
3. **Checks, cheapest first.** The first applicable deterministic check is decisive:
   - **structural:** truncation (`finish_reason=length`), empty answers, and unwarranted refusals. Refusals are matched only at the start of the answer, and ignored when the prompt looks safety-sensitive.
   - **json_schema:** parses the answer and validates it against `response_format`'s schema with `jsonschema`.
   - **tool_calls:** checks that the tool was declared and that its arguments are JSON matching the tool's parameter schema.
   - **python:** runs `ast.parse` on every fenced python block. **Code is never executed on the server.**
   - **self_grade:** only when nothing above applied. Ember grades its own answer as strict JSON (`pass`, `confidence`, `reason`) and must pass with confidence ≥ 0.7. This costs one extra, cheap Ember call, which is counted in the request's cost.
4. **Escalation.** The `model` strategy sends the original request unchanged to `muse-spark-1.3`. The `ember_retry` strategy re-asks Ember with the failure reason, at most 2 times, then returns the best attempt marked `escalated_unresolved`.

### Cost accounting
- **Per call:** `(uncached_in × in_rate + cached × cached_rate + out × out_rate) / 1M`, using the real `usage` object from the API. Meta bills a whole Ember request at long-context rates once input exceeds 200K tokens, and the router does the same.
- **Actual** = primary + verifier + escalation/retries. **Counterfactual** = the same request on the big model alone. **Saved** = counterfactual − actual. Saved **can be negative**: an escalated request pays for Ember, the grader and Spark. The dashboard shows negative savings in red.

### Budget safety
- **The source of truth is the database.** Total spend is `SUM(calls.cost_usd)` over all time, so it survives restarts.
- **Every upstream call reserves a pre-flight estimate first.** If `spent + in-flight + estimate > limit`, the router returns **402 `budget_exceeded`** without calling Meta. Reservations are taken under an asyncio lock, so concurrent requests can't jointly overspend. The development environment adds a $2 cap.
- **When the client sets no `max_tokens`, the router sends `max_tokens=4096` upstream**, so the estimate is a real upper bound. Ember defaults to maximum reasoning effort, and reasoning tokens are billed as output.
- **When usage can't be observed, the call is charged at its upper bound.** This covers upstream timeouts and a client disconnecting mid-stream, and the call is flagged `cost_is_estimate`.
- **The guard fails closed.** If the ledger can't be read, the router returns 503 and makes no upstream call.
- **Running out mid-request degrades instead of failing.** If the budget runs out after Ember answered but before verification or escalation, the router returns Ember's (already paid) answer, marked unverified.

## Honest limitations
- **Self-grade is the same model grading itself.** It catches obvious misses, not subtle errors. Deterministic checks are preferred whenever they apply.
- **The counterfactual is an estimate for non-escalated requests.** It's Ember's token counts priced at Spark's rates, and tokenizers and reasoning lengths differ. Those rows are labelled "est.".
- **Streaming with checks is buffered.** The router waits for the full answer, checks it, then re-emits it as `chat.completion.chunk` events. You get streaming *format*, not lower time-to-first-token. `X-Router-Check: none` passes the upstream stream straight through.
- **Constrained decoding** (Meta's `json_schema` support) means Ember rarely fails the JSON check on syntax. Most JSON escalations will come from semantic schema rules.
- **Rate limiting and the event bus are in-process.** That's fine for a single instance, but not for horizontal scaling.

## Benchmarks
GSM8K and HumanEval runs across `ember_only`, `escalate_only` and `auto` **have not been run yet**, because they need real API calls. Results will be published here as measured, including any unflattering ones.

The harness in [bench/](bench/) sends every item through the running router's `/v1` endpoint with `X-Router-Source: benchmark` and the cache off. Each item is therefore a real, billed call in the same ledger and under the same budget. The server computes accuracy, cost per correct answer, escalation rate and p50 latency from that ledger.

```bash
make bench-estimate SUITE=gsm8k N=100          # worst-case cost from real prices; spends nothing
make bench SUITE=gsm8k N=100 MAX_SPEND=2.50    # real run, stops cleanly at MAX_SPEND
make bench-docker N=50 MAX_SPEND=2.00          # HumanEval, graded in a no-network Docker sandbox
make bench-report                              # markdown table (also on the Benchmarks page)
```

- **GSM8K** uses the first N `test` items and asks for JSON (`reasoning`, `answer`) via `json_schema`. An answer is correct when it equals the number after `####`.
- **HumanEval** uses the first N problems. The model returns one fenced python block, and the provided tests run in a throwaway container (`--network none`, 512 MB, 1 CPU, 10 s). That happens on your machine, never on the router.
- **Before sending each item, `run` reserves its worst-case cost.** If `--max-spend` would be exceeded, it stops and records the run as `aborted` with its real partial numbers.

## What it cost to build
Real spend from the ledger, broken down by source (`api`, `playground`, `benchmark`), is shown on the dashboard (`/admin/api/stats` → `spend_by_source`). **Spend so far: $0.00.** No upstream call has been billed yet.

## Run locally

```bash
cp .env.example .env          # set META_API_KEY, ROUTER_API_KEYS, ADMIN_TOKEN
make install                  # uv sync (server) + npm install (web)
cd web && npm run build       # dashboard is served by the API at /
make dev                      # http://localhost:8080
make verify                   # M0: list upstream models + one tiny real Ember call
make smoke                    # one real request through the running router
make check                    # ruff + mypy + pytest + tsc + eslint
```

For dashboard development, run `npm run dev` in `web/`. Vite proxies `/admin/api` and `/v1` to `:8080`.

### Demo mode (synthetic data)

To see the whole dashboard populated without spending anything, run a separate **demo instance**. It uses a simulated Meta API (no network, no cost) and its own database (`data/demo.db`), so your real ledger and budget are never touched.

```bash
make demo-seed     # ~a week of synthetic traffic + benchmark runs, pushed through the real pipeline
make demo          # http://localhost:8090 (same ADMIN_TOKEN)
```

- **Every page carries an "all data here is simulated" banner.** The seeded benchmark runs are noted as synthetic.
- **The simulator makes Ember fail realistically some of the time:** invalid JSON, a missing field, a Python syntax error, a refusal or a truncation. That exercises the checks and escalation paths.
- **Costs come from the real price table** applied to simulated token counts.
- **Don't quote demo numbers as results.** Real measurements come from the normal instance (`make dev`) and `make bench`.

### Deploy (Fly.io)

```bash
fly launch --no-deploy --copy-config        # choose your own app name
fly volumes create data --size 1            # SQLite ledger lives here
fly secrets set META_API_KEY=... ROUTER_API_KEYS=... ADMIN_TOKEN=... BUDGET_LIMIT_USD=...
fly deploy
BUDGET_ROUTER_URL=https://<app>.fly.dev/v1 BUDGET_ROUTER_KEY=... python examples/python_openai_sdk.py
```

- **The image** is multi-stage: Node builds the dashboard, then a Python slim stage runs `alembic upgrade head` and uvicorn on `:8080`. `/healthz` reports database status and budget remaining, and Fly uses it as the health check.
- **Run a single machine.** The ledger is SQLite on one volume, and reservations are held in memory.
- **The local and deployed routers keep separate ledgers.** Set the deployed `BUDGET_LIMIT_USD` to what's left of the total, so the two together can't exceed it.
- **Fallback:** a Render web service with a persistent disk mounted at `/data`.

### Environment

| Variable | Default | Meaning |
|---|---|---|
| `META_API_KEY` | — | Meta Model API key. Server-side only, never logged |
| `META_BASE_URL` | `https://api.meta.ai/v1` | |
| `EMBER_MODEL` / `ESCALATION_MODEL` | `muse-ember-1.0` / `muse-spark-1.3` | Must have entries in [config/pricing.yaml](config/pricing.yaml), or the server refuses to start |
| `ESCALATION_STRATEGY` | `model` | `model` or `ember_retry` |
| `COUNTERFACTUAL_MODEL` | escalation model | Prices "what you'd have paid" |
| `BUDGET_LIMIT_USD` / `DEV_SPEND_LIMIT_USD` | `10.00` / `2.00` | Hard caps. The dev cap applies when `APP_ENV=development` |
| `BUDGET_WARN_FRACTION` | `0.8` | Fraction of the limit at which the dashboard warns |
| `ROUTER_API_KEYS` | — | Comma-separated client keys. Stored only as SHA-256 hashes |
| `ADMIN_TOKEN` | — | Dashboard and admin API |
| `DATABASE_URL` | `<repo>/data/router.db` | `sqlite:////data/router.db` in Docker |
| `SELF_GRADE_THRESHOLD` | `0.7` | |
| `DEFAULT_MAX_TOKENS` | `4096` | Cap sent upstream when the client sets none |
| `VERIFIER_REASONING_EFFORT` | `low` | Reasoning effort for the self-grade call |
| `CACHE_TTL_SECONDS` | `86400` | |
| `RATE_LIMIT_PER_MINUTE` | `60` | Per router key |

Prices come from Meta's [pricing page](https://dev.meta.ai/docs/pricing-rate-limits), checked 2026-11-26. They are recorded with their source in `config/pricing.yaml`.
