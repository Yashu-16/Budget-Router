"""Demo mode: a simulated Meta Model API and a history seeder.

Everything here is SYNTHETIC and only ever touches the demo database (data/demo.db by
default). The simulated upstream makes no network calls and costs nothing; the router
pipeline, checks, cache, ledger and cost math still run for real on top of it, so all
the numbers are internally consistent - just not measured against Meta's API.

    DEMO_MODE=true uv run python -m app.demo seed [--reset]   # build ~a week of history
    DEMO_MODE=true uv run uvicorn app.main:create_app --factory --port 8090
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import time
from datetime import timedelta
from typing import Any

import httpx

# ----------------------------------------------------------------------------- simulated upstream

EMBER = "muse-ember"
GRADER_MARK = "You are a strict reviewer."
REFUSAL = "I can't help with that request."

_PATTERN_SAMPLES = ["2026-03-03", "INV-2291", "TCK-4812", "A1", "ok", "+1-555-0142", "user@example.com", "x"]

_TEXT_ANSWERS = [
    "Here's a concise answer: the key point is that the system trades a small amount of latency for a large "
    "reduction in cost, and the trade-off holds as long as the checks catch the failures that matter.",
    "In short: start with the simplest option that meets the requirement, measure it, and only add "
    "complexity where the measurements say it is needed.",
    "The main difference is scope. The first approach optimizes for flexibility; the second optimizes for "
    "predictability and is usually the better default for small teams.",
    "Three practical steps: define what 'good' looks like, automate the check for it, and route anything "
    "that fails the check to a stronger option.",
]


def _rng_for(body: dict[str, Any]) -> random.Random:
    # Fresh randomness per call (so retries can differ), seeded for reproducible seeding runs.
    return random.Random(random.getrandbits(64))


def fake_instance(schema: dict[str, Any], rng: random.Random, depth: int = 0) -> Any:
    if "enum" in schema:
        return rng.choice(schema["enum"])
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "string")
    if kind == "object" or "properties" in schema:
        props = schema.get("properties") or {}
        return {k: fake_instance(v, rng, depth + 1) for k, v in props.items()}
    if kind == "array":
        return [fake_instance(schema.get("items") or {"type": "string"}, rng, depth + 1) for _ in range(rng.randint(1, 3))]
    if kind == "integer":
        lo = int(schema.get("minimum", 0))
        return rng.randint(lo, int(schema.get("maximum", lo + 90)))
    if kind == "number":
        return round(rng.uniform(1, 2000), 2)
    if kind == "boolean":
        return rng.random() < 0.5
    if "pattern" in schema:
        for sample in _PATTERN_SAMPLES:
            if re.fullmatch(schema["pattern"], sample):
                return sample
    return rng.choice(["Northwind Traders", "positive", "Pune", "Acme Corp", "billing", "high"])


def _break_instance(instance: Any, schema: dict[str, Any], rng: random.Random) -> str:
    """Ember's realistic JSON failures: prose wrapper, a missing field, or a wrong type."""
    roll = rng.random()
    if roll < 0.35:
        return "Sure! Here is the JSON you asked for:\n" + json.dumps(instance)
    if isinstance(instance, dict) and instance:
        broken = dict(instance)
        key = rng.choice(list(broken))
        if roll < 0.7:
            broken.pop(key)
        else:
            broken[key] = "unknown" if not isinstance(broken[key], str) else 42
        return json.dumps(broken)
    return "{" + json.dumps(instance)[1:-1]


def _last_user(body: dict[str, Any]) -> str:
    for m in reversed(body.get("messages") or []):
        if m.get("role") == "user":
            c = m.get("content")
            return c if isinstance(c, str) else json.dumps(c)
    return ""


class SimulatedUpstream(httpx.AsyncBaseTransport):
    """Stands in for https://api.meta.ai/v1 in demo mode. No network, no spend."""

    def __init__(self, *, latency: bool = True, ember_fail_rate: float = 0.12) -> None:
        self.latency = latency
        self.fail = ember_fail_rate

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/models"):
            return httpx.Response(200, json={"object": "list", "data": [
                {"id": "muse-ember-1.0", "object": "model"}, {"id": "muse-spark-1.3", "object": "model"}]})
        if not path.endswith("/chat/completions"):
            return httpx.Response(404, json={"error": {"message": "not found"}})

        body = json.loads(await request.aread())
        model = body.get("model", "")
        rng = _rng_for(body)
        if rng.random() < 0.006:
            return httpx.Response(503, json={"error": {"message": "simulated upstream overload", "type": "server_error"}})
        data, delay = self._complete(body, model, rng)
        if self.latency:
            await asyncio.sleep(delay)
        if body.get("stream"):
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=self._sse(data))
        return httpx.Response(200, json=data)

    def _complete(self, body: dict[str, Any], model: str, rng: random.Random) -> tuple[dict[str, Any], float]:
        is_ember = model.startswith(EMBER)
        messages = body.get("messages") or []
        is_grader = bool(messages) and str(messages[0].get("content", "")).startswith(GRADER_MARK)
        prompt = _last_user(body)
        rf = body.get("response_format") or {}
        fail = is_ember and rng.random() < self.fail
        finish = "stop"
        tool_calls = None

        if is_grader:
            passed = rng.random() < 0.86
            conf = rng.uniform(0.74, 0.97) if passed else rng.uniform(0.35, 0.9)
            reason = rng.choice(["Answer is correct and follows the format.", "Covers the request accurately.",
                                 "Concise and on topic."]) if passed else rng.choice(
                ["Misses part of the request.", "Ignores the requested length.", "Contains an unsupported claim."])
            content = json.dumps({"pass": passed, "confidence": round(conf, 2), "reason": reason})
        elif body.get("tools") and body.get("tool_choice") != "none":
            fn = body["tools"][0]["function"]
            args = fake_instance(fn.get("parameters") or {"type": "object"}, rng)
            raw = json.dumps(args)
            if fail and isinstance(args, dict) and args:
                raw = json.dumps({k + "_": v for k, v in args.items()})  # wrong argument names
            tool_calls = [{"id": f"call_{rng.getrandbits(32):08x}", "type": "function",
                           "function": {"name": fn["name"], "arguments": raw}}]
            content = None
        elif rf.get("type") in ("json_schema", "json_object"):
            schema = (rf.get("json_schema") or {}).get("schema") or {"type": "object", "properties": {
                "label": {"type": "string"}, "score": {"type": "number"}}}
            instance = fake_instance(schema, rng)
            content = _break_instance(instance, schema, rng) if fail else json.dumps(instance)
        elif re.search(r"\bpython\b", prompt, re.IGNORECASE):
            name = (re.search(r"`(\w+)\(", prompt) or re.search(r"function (\w+)", prompt))
            fn_name = name.group(1) if name else "solve"
            colon = "" if fail else ":"
            content = (f"```python\ndef {fn_name}(*args){colon}\n    \"\"\"Simulated solution.\"\"\"\n"
                       f"    result = []\n    for item in args:\n        result.append(item)\n    return result\n```")
        else:
            if fail and rng.random() < 0.3:
                content = REFUSAL
            else:
                content = rng.choice(_TEXT_ANSWERS)
            if fail and content != REFUSAL:
                finish = "length"

        prompt_tokens = math.ceil(len(json.dumps(messages)) / 3.6) + rng.randint(0, 24)
        cached = int(prompt_tokens * rng.uniform(0.4, 0.8)) if prompt_tokens > 300 and rng.random() < 0.25 else 0
        visible = math.ceil(len(content or json.dumps(tool_calls)) / 4)
        if is_grader:
            reasoning = rng.randint(20, 140)
        elif is_ember:
            reasoning = rng.randint(120, 1400)
        else:
            reasoning = rng.randint(80, 900)
        completion = visible + reasoning
        delay = (rng.uniform(0.25, 0.7) if is_grader else rng.uniform(0.5, 2.0) if is_ember
                 else rng.uniform(1.4, 4.2))
        message: dict[str, Any] = {"role": "assistant", "content": content}
        if tool_calls:
            message["tool_calls"] = tool_calls
            finish = "tool_calls"
        return {
            "id": f"chatcmpl-sim-{rng.getrandbits(48):012x}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion,
                "total_tokens": prompt_tokens + completion,
                "prompt_tokens_details": {"cached_tokens": cached},
                "completion_tokens_details": {"reasoning_tokens": reasoning},
            },
        }, delay

    @staticmethod
    def _sse(data: dict[str, Any]) -> bytes:
        base = {"id": data["id"], "object": "chat.completion.chunk", "created": data["created"], "model": data["model"]}
        msg = data["choices"][0]["message"]
        text = msg.get("content") or ""
        chunks = [{**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]}]
        for i in range(0, len(text), 24):
            chunks.append({**base, "choices": [{"index": 0, "delta": {"content": text[i:i + 24]}, "finish_reason": None}]})
        chunks.append({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": data["choices"][0]["finish_reason"]}]})
        chunks.append({**base, "choices": [], "usage": data["usage"]})
        return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


# ----------------------------------------------------------------------------- seeder

_TEXTS = [
    "Our Q3 support volume rose 18% while median first-response time fell from 4.2 to 2.9 hours after we added "
    "a triage rota and canned replies for the ten most common billing questions.",
    "The migration moved 1.2 TB from the legacy Postgres cluster to the new managed instance over a weekend, "
    "with 14 minutes of read-only time and no data loss; two reporting jobs still point at the old host.",
    "Customers on the starter plan mostly churn in month two, usually after a failed import; those who "
    "complete onboarding within 48 hours retain at nearly twice the rate.",
    "The incident began when a config push disabled connection pooling, saturating the database; rollback "
    "took 22 minutes because the deploy pipeline was itself waiting on the database.",
    "The team proposes replacing the nightly batch export with change-data-capture, cutting data freshness "
    "from 24 hours to under five minutes at roughly the same infrastructure cost.",
    "User interviews showed that people trust the dashboard numbers more when each figure links to the raw "
    "rows behind it, even if they rarely click through.",
]

_SCHEMAS: list[tuple[str, dict[str, Any]]] = [
    ("Extract the invoice fields as JSON: 'Invoice INV-2291 from Northwind Traders, issued 3 March 2026, total "
     "EUR 1,284.50, net 30.'", {
        "type": "object", "additionalProperties": False,
        "required": ["invoice_id", "vendor", "issued_on", "currency", "total", "net_days"],
        "properties": {"invoice_id": {"type": "string", "pattern": "^INV-[0-9]{4}$"}, "vendor": {"type": "string"},
                       "issued_on": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
                       "currency": {"type": "string", "enum": ["USD", "EUR", "GBP"]}, "total": {"type": "number"},
                       "net_days": {"type": "integer", "minimum": 0}}}),
    ("Classify this support ticket and return JSON: 'I was charged twice for my March subscription, please "
     "refund one of them.'", {
        "type": "object", "additionalProperties": False, "required": ["category", "urgency", "sentiment"],
        "properties": {"category": {"type": "string", "enum": ["billing", "bug", "how-to", "account"]},
                       "urgency": {"type": "string", "enum": ["low", "medium", "high"]},
                       "sentiment": {"type": "string", "enum": ["negative", "neutral", "positive"]}}}),
    ("Pull the contact details out as JSON: 'Reach Priya Raman at the Pune office, priya.raman@example.com, "
     "+1-555-0142.'", {
        "type": "object", "additionalProperties": False, "required": ["name", "city", "email", "phone"],
        "properties": {"name": {"type": "string"}, "city": {"type": "string"},
                       "email": {"type": "string"}, "phone": {"type": "string"}}}),
    ("Return JSON with the product review's rating (1-5) and up to three key complaints: 'Battery is great "
     "but the strap broke in a week and support never replied.'", {
        "type": "object", "additionalProperties": False, "required": ["rating", "complaints"],
        "properties": {"rating": {"type": "integer", "minimum": 1, "maximum": 5},
                       "complaints": {"type": "array", "items": {"type": "string"}}}}),
]

_CODE = [
    "Write a Python function `slugify(title: str) -> str` that lowercases, strips punctuation and joins words "
    "with hyphens.",
    "Write a Python function `chunk(items: list, size: int) -> list[list]` that splits a list into chunks.",
    "Fix this Python so it returns the running total: def running_total(xs): total = 0 for x in xs total += x "
    "return total",
    "Write a Python function `is_valid_ipv4(s: str) -> bool` without using the ipaddress module.",
    "Write a Python function `dedupe_keep_order(xs: list) -> list`.",
]

_QA = [
    "What's the difference between a process and a thread? Two sentences.",
    "Suggest three names for an internal tool that tracks API spend.",
    "Explain idempotency keys to a junior developer in under 80 words.",
    "Write a polite two-line reply declining a meeting on Friday.",
    "Is it better to cache at the CDN or the application layer for a read-heavy JSON API? Short answer.",
    "Rewrite this sentence to be clearer: 'The thing with the deploy is that it sometimes kind of fails.'",
    "Give me a regex that matches a US ZIP code, with a one-line explanation.",
    "What does p50 latency mean, in one sentence?",
]

_TOOLS = [{
    "type": "function",
    "function": {"name": "create_calendar_event", "parameters": {
        "type": "object", "additionalProperties": False, "required": ["title", "date", "duration_minutes"],
        "properties": {"title": {"type": "string"}, "date": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
                       "duration_minutes": {"type": "integer", "minimum": 5}}}},
}]


def _sample_request(rng: random.Random) -> dict[str, Any]:
    kind = rng.choices(["summary", "json", "code", "qa", "tool"], weights=[30, 25, 15, 25, 5])[0]
    tag = f" (ref {rng.randint(1000, 9999)})" if rng.random() < 0.8 else ""
    body: dict[str, Any]
    if kind == "summary":
        body = {"messages": [{"role": "user", "content": f"Summarize in one sentence{tag}: {rng.choice(_TEXTS)}"}]}
    elif kind == "json":
        prompt, schema = rng.choice(_SCHEMAS)
        body = {"messages": [{"role": "user", "content": prompt + tag}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "out", "schema": schema, "strict": True}}}
    elif kind == "code":
        body = {"messages": [{"role": "user", "content": rng.choice(_CODE) + tag}]}
    elif kind == "qa":
        body = {"messages": [{"role": "user", "content": rng.choice(_QA) + tag}]}
    else:
        body = {"messages": [{"role": "user", "content": f"Book a 30 minute design review next Tuesday{tag}."}],
                "tools": _TOOLS}
    if rng.random() < 0.65:
        body["temperature"] = 0
    else:
        body["temperature"] = 0.7
    return body


_BENCH: dict[str, dict[str, float | dict[str, float]]] = {  # (suite, mode) -> P(correct | route)
    "gsm8k": {"ember_only": 0.84, "escalate_only": 0.94, "auto": {"ember": 0.87, "escalated": 0.93}},
    "humaneval": {"ember_only": 0.71, "escalate_only": 0.88, "auto": {"ember": 0.76, "escalated": 0.86}},
}


def _bench_body(suite: str, i: int, rng: random.Random) -> dict[str, Any]:
    if suite == "gsm8k":
        a, b, c = rng.randint(3, 40), rng.randint(2, 12), rng.randint(5, 90)
        q = (f"[gsm8k #{i}] A bakery sells {a} trays of rolls with {b} rolls each, then bakes {c} more rolls. "
             "How many rolls does it have?")
        return {"messages": [{"role": "user", "content": q}], "max_tokens": 4096, "response_format": {
            "type": "json_schema", "json_schema": {"name": "solution", "strict": True, "schema": {
                "type": "object", "additionalProperties": False, "required": ["reasoning", "answer"],
                "properties": {"reasoning": {"type": "string"}, "answer": {"type": "number"}}}}}}
    return {"messages": [{"role": "user", "content": f"[humaneval HumanEval/{i}] Complete the following Python "
                          f"function and return one fenced python block: `task_{i}(values)`"}], "max_tokens": 4096}


async def seed(days: int, n: int, reset: bool, seed_value: int) -> None:
    from sqlalchemy import delete, select

    from app.api.admin import finalize_run
    from app.db.models import BenchmarkItem, BenchmarkRun, CacheEntry, CallRow, RequestRow, utcnow
    from app.db.session import upgrade_to_head
    from app.main import build_services
    from app.router_engine import RouterContext, RouterError
    from app.settings import Settings

    settings = Settings(demo_mode=True, upstream_max_retries=0, budget_limit_usd=10.0, app_env="production")  # type: ignore[call-arg]
    if not settings.db_url.endswith("demo.db"):
        raise SystemExit(f"refusing to seed {settings.db_url}: demo data only goes into a *demo.db database")
    random.seed(seed_value)
    rng = random.Random(seed_value)
    upgrade_to_head(settings.db_url)
    svc = build_services(settings, SimulatedUpstream(latency=False))

    with svc.session_factory.begin() as s:
        existing = s.scalar(select(RequestRow.id).limit(1))
        if existing and not reset:
            raise SystemExit("demo.db already has data; pass --reset to rebuild it")
        for model in (BenchmarkItem, BenchmarkRun, CallRow, CacheEntry, RequestRow):
            s.execute(delete(model))

    async def send(body: dict[str, Any], ctx: RouterContext) -> str | None:
        try:
            return (await svc.engine.handle(body, ctx)).request_id
        except RouterError as e:
            return e.request_id

    # 1) ~a week of mixed API + playground traffic, growing over time
    traffic: list[str] = []
    for i in range(n):
        body = _sample_request(rng)
        source = "playground" if rng.random() < 0.08 else "api"
        mode = "auto" if rng.random() < 0.94 else rng.choice(["ember_only", "escalate_only"])
        check = "none" if rng.random() < 0.03 else "auto"
        rid = await send(body, RouterContext(mode=mode, check=check, source=source,
                                             api_key_hash="demo" if source == "api" else "playground"))
        if rid:
            traffic.append(rid)
        if (i + 1) % 100 == 0:
            print(f"  traffic {i + 1}/{n}")

    # 2) benchmark runs: gsm8k N=100 and humaneval N=50 across the three modes
    bench_rids: list[tuple[str, str, list[tuple[str, str | None]]]] = []
    for suite, size in (("gsm8k", 100), ("humaneval", 50)):
        for mode in ("ember_only", "escalate_only", "auto"):
            rows = []
            for i in range(size):
                rid = await send(_bench_body(suite, i, rng), RouterContext(
                    mode=mode, check="auto", cache_header="off", source="benchmark", api_key_hash="bench"))
                rows.append((str(i) if suite == "gsm8k" else f"HumanEval/{i}", rid))
            bench_rids.append((suite, mode, rows))
            print(f"  benchmark {suite}/{mode} done")

    # 3) spread everything over the last `days` days with realistic timing
    now = utcnow()
    start = now - timedelta(days=days)
    with svc.session_factory.begin() as s:
        def stamp(rid: str, when: Any) -> None:
            row = s.get(RequestRow, rid)
            if row is None:
                return
            row.created_at = when
            calls = s.scalars(select(CallRow).where(CallRow.request_id == rid)).all()
            total = 0
            for c in calls:
                if c.role == "verifier":
                    c.latency_ms = rng.randint(280, 900)
                elif c.model.startswith(EMBER):
                    c.latency_ms = rng.randint(550, 2300)
                else:
                    c.latency_ms = rng.randint(1500, 4800)
                c.created_at = when
                total += c.latency_ms
            row.latency_ms = rng.randint(3, 14) if row.route == "cache" else total + rng.randint(4, 30)

        # traffic: growth curve + daytime peaks, kept in order so cumulative lines are monotone
        points = sorted(
            start + timedelta(seconds=days * 86400 * (rng.random() ** 0.75)) for _ in traffic
        )
        points = [p + timedelta(hours=3 * math.sin(p.hour / 24 * 2 * math.pi)) for p in points]
        for rid, when in zip(traffic, sorted(points), strict=True):
            stamp(rid, min(when, now - timedelta(minutes=2)))

        bench_day = start + timedelta(days=max(days - 2, 1), hours=10)
        # One fixed difficulty per item, shared by every mode, so the modes are compared on the same items.
        difficulty = {suite: [rng.random() for _ in range(size)] for suite, size in (("gsm8k", 100), ("humaneval", 50))}
        for k, (suite, mode, rows) in enumerate(bench_rids):
            run_start = bench_day + timedelta(minutes=40 * k)
            run = BenchmarkRun(suite=suite, mode=mode, n_items=len(rows), started_at=run_start, status="running",
                               dataset_revision="demo", git_sha="demo")
            s.add(run)
            s.flush()
            probs = _BENCH[suite][mode]
            for j, (item_id, rid) in enumerate(rows):
                if rid:
                    stamp(rid, run_start + timedelta(seconds=6 * j))
                req = s.get(RequestRow, rid) if rid else None
                if req is None or req.route == "error":
                    correct, detail = False, "HTTP error (simulated)"
                else:
                    route = req.route if req.route in ("ember", "escalated") else "escalated"
                    p = probs[route] if isinstance(probs, dict) else probs
                    correct = difficulty[suite][j] < p
                    detail = f"[{req.route}] simulated {'pass' if correct else 'fail'}"
                s.add(BenchmarkItem(run_id=run.id, item_id=item_id, request_id=rid, correct=correct, detail=detail))
            s.flush()
            finalize_run(s, run, "complete", "DEMO DATA: simulated upstream and synthetic grading")
            run.finished_at = run_start + timedelta(seconds=6 * len(rows) + 30)
        s.execute(delete(CacheEntry))  # don't let seeded answers leak into live demo traffic

    spent = svc.ledger.total_spent()
    print(f"seeded {len(traffic)} requests + {sum(len(r) for _, _, r in bench_rids)} benchmark items "
          f"into {settings.db_url} (simulated spend ${spent:.4f})")
    await svc.upstream.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.demo")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("seed", help="fill data/demo.db with a synthetic history")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("-n", type=int, default=650, help="number of traffic requests")
    p.add_argument("--reset", action="store_true", help="wipe demo.db first")
    p.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    asyncio.run(seed(args.days, args.n, args.reset, args.seed))


if __name__ == "__main__":
    main()
