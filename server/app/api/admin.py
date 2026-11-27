"""/admin/api/* - dashboard data, playground, benchmarks, live SSE events.

Everything here reads the real ledger. Nothing is seeded or synthesized: an empty
database yields zero counts and nulls, and the dashboard renders empty states.
"""

from __future__ import annotations

import asyncio
import json
import statistics
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse

from app.api.deps import admin_token_ok, services
from app.api.errors import ApiError, from_router_error
from app.auth import bearer_token
from app.db.models import BenchmarkItem, BenchmarkRun, CallRow, RequestRow, utcnow
from app.events import EventBus
from app.ledger import iso, serialize_call, serialize_request
from app.router_engine import CHECKS, MODES, RouterContext, RouterError

ESCALATED = ("escalated", "escalated_unresolved")
WINDOWS = {"all": None, "24h": timedelta(hours=24), "1h": timedelta(hours=1)}


def require_admin(request: Request) -> None:
    if not admin_token_ok(bearer_token(request), request):
        raise ApiError(401, "Invalid admin token.", "authentication_error", "invalid_admin_token")


router = APIRouter(prefix="/admin/api")
protected = APIRouter(prefix="/admin/api", dependencies=[Depends(require_admin)])


def _since(window: str) -> datetime | None:
    if window not in WINDOWS:
        raise ApiError(400, "window must be all, 24h or 1h", "invalid_request_error")
    delta = WINDOWS[window]
    return utcnow() - delta if delta else None


def _p50(values: list[int]) -> int | None:
    return int(statistics.median(values)) if values else None


# ------------------------------------------------------------------ stats

@protected.get("/stats")
def stats(request: Request, window: str = "all") -> dict[str, Any]:
    svc = services(request)
    since = _since(window)
    with svc.session_factory() as s:
        q = select(RequestRow).where(RequestRow.route.is_not(None))
        if since:
            q = q.where(RequestRow.created_at >= since)
        rows = s.scalars(q).all()

        spend_by_source = {
            src: float(total or 0.0)
            for src, total in s.execute(
                select(RequestRow.source, func.sum(CallRow.cost_usd))
                .join(CallRow, CallRow.request_id == RequestRow.id)
                .group_by(RequestRow.source)
            ).all()
        }

    ok = [r for r in rows if r.route != "error"]
    routes = {k: sum(1 for r in ok if r.route == k) for k in ("ember", "escalated", "escalated_unresolved", "cache")}
    checked = routes["ember"] + routes["escalated"] + routes["escalated_unresolved"]
    actual = sum(r.actual_cost_usd or 0.0 for r in rows)
    counterfactual = sum(r.counterfactual_cost_usd or 0.0 for r in ok)
    saved = sum(r.saved_usd or 0.0 for r in ok)

    failures: dict[tuple[str, str], int] = {}
    for r in ok:
        if r.check_passed is False and r.check_name:
            reason = (r.check_reason or "").split(" | ")[0].split(":")[0].strip()[:90] or "unspecified"
            failures[(r.check_name, reason)] = failures.get((r.check_name, reason), 0) + 1
    top_failures = [
        {"check": k[0], "reason": k[1], "count": n}
        for k, n in sorted(failures.items(), key=lambda kv: -kv[1])[:8]
    ]

    n = len(ok)
    return {
        "window": window,
        "budget": svc.budget.status().as_dict(),
        "requests": n,
        "errors": len(rows) - n,
        "routes": routes,
        "actual_cost_usd": actual,
        "counterfactual_cost_usd": counterfactual,
        "saved_usd": saved,
        "savings_pct": (saved / counterfactual) if counterfactual > 0 else None,
        "ember_handled_pct": (routes["ember"] / n) if n else None,
        "escalation_rate": ((routes["escalated"] + routes["escalated_unresolved"]) / checked) if checked else None,
        "cache_hit_rate": (routes["cache"] / n) if n else None,
        "p50_latency_ms": _p50([r.latency_ms for r in ok if r.latency_ms is not None]),
        "cost_per_1k_requests_usd": (actual / n * 1000) if n else None,
        "estimated_counterfactual_share": (
            sum(1 for r in ok if r.counterfactual_is_estimate) / n if n else None
        ),
        "top_failure_reasons": top_failures,
        "spend_by_source": spend_by_source,
    }


@protected.get("/timeseries")
def timeseries(request: Request, bucket: Literal["minute", "hour"] = "minute") -> dict[str, Any]:
    fmt = "%Y-%m-%dT%H:%M:00" if bucket == "minute" else "%Y-%m-%dT%H:00:00"
    key = func.strftime(fmt, RequestRow.created_at)
    with services(request).session_factory() as s:
        result = s.execute(
            select(
                key.label("t"),
                func.count(),
                func.coalesce(func.sum(RequestRow.actual_cost_usd), 0.0),
                func.coalesce(func.sum(RequestRow.counterfactual_cost_usd), 0.0),
            )
            .where(RequestRow.route.is_not(None), RequestRow.route != "error")
            .group_by("t")
            .order_by("t")
        ).all()
    points, cum_a, cum_c = [], 0.0, 0.0
    for t, count, a, c in result:
        cum_a += float(a)
        cum_c += float(c)
        points.append({"t": f"{t}Z", "requests": count, "actual_usd": float(a), "counterfactual_usd": float(c),
                       "cum_actual_usd": cum_a, "cum_counterfactual_usd": cum_c})
    return {"bucket": bucket, "points": points}


# ------------------------------------------------------------------ requests

@protected.get("/requests")
def list_requests(
    request: Request,
    route: str | None = None,
    check: str | None = None,
    source: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    q = select(RequestRow).where(RequestRow.route.is_not(None))
    if route:
        q = q.where(RequestRow.route == route)
    if check:
        q = q.where(RequestRow.check_name == check)
    if source:
        q = q.where(RequestRow.source == source)
    if since:
        q = q.where(RequestRow.created_at >= since.replace(tzinfo=None))
    if until:
        q = q.where(RequestRow.created_at <= until.replace(tzinfo=None))
    with services(request).session_factory() as s:
        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = s.scalars(q.order_by(RequestRow.created_at.desc()).limit(limit).offset(offset)).all()
        return {"total": total, "limit": limit, "offset": offset, "items": [serialize_request(r) for r in rows]}


def _fmt_rate(x: float | None) -> str:
    return "n/a" if x is None else f"${x:g}"


@protected.get("/requests/{request_id}")
def get_request(request: Request, request_id: str) -> dict[str, Any]:
    svc = services(request)
    with svc.session_factory() as s:
        row = s.get(RequestRow, request_id)
        if row is None:
            raise ApiError(404, "Request not found.", "not_found_error")
        calls = s.scalars(select(CallRow).where(CallRow.request_id == request_id).order_by(CallRow.id)).all()
        req, call_dicts = serialize_request(row), [serialize_call(c) for c in calls]

    lines: list[str] = []
    for c in calls:
        if c.cost_is_estimate:
            lines.append(f"{c.role} {c.model}: usage unavailable (status {c.upstream_status}); "
                         f"charged pre-flight upper bound = ${c.cost_usd:.6f}")
            continue
        if c.upstream_status is not None and c.upstream_status >= 400:
            lines.append(f"{c.role} {c.model}: upstream {c.upstream_status}, not billed = ${c.cost_usd:.6f}")
            continue
        if c.model not in svc.pricing.models:
            lines.append(f"{c.role} {c.model}: ${c.cost_usd:.6f}")
            continue
        rates = svc.pricing.get(c.model).rates_for(c.prompt_tokens)
        uncached = max(c.prompt_tokens - c.cached_tokens, 0)
        lines.append(
            f"{c.role} {c.model}: ({uncached:,} in × {_fmt_rate(rates.input_per_mtok)} + "
            f"{c.cached_tokens:,} cached × {_fmt_rate(rates.cached_rate)} + "
            f"{c.completion_tokens:,} out × {_fmt_rate(rates.output_per_mtok)}) / 1M = ${c.cost_usd:.6f}"
        )
    lines.append(f"actual = ${row.actual_cost_usd:.6f}")
    if row.counterfactual_cost_usd is not None:
        basis = ("estimate: this request's tokens priced at " if row.counterfactual_is_estimate
                 else "real usage on ")
        lines.append(f"counterfactual ({basis}{svc.settings.counterfactual}) = ${row.counterfactual_cost_usd:.6f}")
    if row.saved_usd is not None:
        lines.append(f"saved = counterfactual − actual = ${row.saved_usd:.6f}")
    return {"request": req, "calls": call_dicts, "cost_math": lines}


# ------------------------------------------------------------------ config

@protected.get("/config")
def config(request: Request) -> dict[str, Any]:
    s = services(request).settings
    return {
        "ember_model": s.ember_model,
        "escalation_model": s.escalation_target,
        "escalation_strategy": s.escalation_strategy,
        "counterfactual_model": s.counterfactual,
        "budget_limit_usd": s.budget_limit_usd,
        "effective_limit_usd": s.spend_limit_usd,
        "dev_spend_limit_usd": s.dev_spend_limit_usd,
        "budget_warn_fraction": s.budget_warn_fraction,
        "self_grade_threshold": s.self_grade_threshold,
        "verifier_reasoning_effort": s.verifier_reasoning_effort,
        "default_max_tokens": s.default_max_tokens,
        "cache_ttl_seconds": s.cache_ttl_seconds,
        "rate_limit_per_minute": s.rate_limit_per_minute,
        "app_env": s.app_env,
        "demo_mode": s.demo_mode,
        "pricing": services(request).pricing.as_dict(),
    }


# ------------------------------------------------------------------ playground

class PlaygroundIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=20_000)
    system: str | None = Field(None, max_length=8_000)
    mode: str = "auto"
    check: str = "auto"
    response_format: dict[str, Any] | None = None
    max_tokens: int | None = Field(None, ge=1, le=32_768)
    temperature: float | None = Field(None, ge=0, le=2)
    cache: bool = True


@protected.post("/playground")
async def playground(request: Request, payload: PlaygroundIn) -> dict[str, Any]:
    svc = services(request)
    if payload.mode not in MODES or payload.check not in CHECKS:
        raise ApiError(400, "invalid mode or check", "invalid_request_error")
    messages: list[dict[str, Any]] = []
    if payload.system:
        messages.append({"role": "system", "content": payload.system})
    messages.append({"role": "user", "content": payload.prompt})
    body: dict[str, Any] = {"messages": messages}
    for field in ("response_format", "max_tokens", "temperature"):
        value = getattr(payload, field)
        if value is not None:
            body[field] = value
    ctx = RouterContext(mode=payload.mode, check=payload.check, cache_header=None if payload.cache else "off",
                        source="playground", api_key_hash="playground")
    try:
        r = await svc.engine.handle(body, ctx)
    except RouterError as err:
        raise from_router_error(err) from err
    choice = (r.response.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    return {
        "request_id": r.request_id,
        "route": r.route,
        "check": None if r.check is None else {
            "name": r.check.name, "passed": r.check.passed, "confidence": r.check.confidence,
            "reason": r.check.reason,
        },
        "answer": msg.get("content"),
        "tool_calls": msg.get("tool_calls"),
        "model": r.response.get("model"),
        "actual_cost_usd": r.actual_usd,
        "counterfactual_cost_usd": r.counterfactual_usd,
        "counterfactual_is_estimate": r.counterfactual_is_estimate,
        "saved_usd": r.saved_usd,
        "latency_ms": r.latency_ms,
        "steps": r.steps,
    }


# ------------------------------------------------------------------ benchmarks

def _serialize_run(run: BenchmarkRun) -> dict[str, Any]:
    return {
        "id": run.id, "suite": run.suite, "mode": run.mode, "n_items": run.n_items,
        "started_at": iso(run.started_at), "finished_at": iso(run.finished_at), "status": run.status,
        "accuracy": run.accuracy, "total_cost_usd": run.total_cost_usd, "cost_per_correct": run.cost_per_correct,
        "escalation_rate": run.escalation_rate, "p50_latency_ms": run.p50_latency_ms,
        "dataset_revision": run.dataset_revision, "git_sha": run.git_sha, "notes": run.notes,
    }


@protected.get("/benchmarks")
def list_benchmarks(request: Request) -> dict[str, Any]:
    with services(request).session_factory() as s:
        runs = s.scalars(select(BenchmarkRun).order_by(BenchmarkRun.started_at.desc())).all()
        return {"items": [_serialize_run(r) for r in runs]}


@protected.get("/benchmarks/{run_id}")
def get_benchmark(request: Request, run_id: int) -> dict[str, Any]:
    with services(request).session_factory() as s:
        run = s.get(BenchmarkRun, run_id)
        if run is None:
            raise ApiError(404, "Benchmark run not found.", "not_found_error")
        items = s.scalars(select(BenchmarkItem).where(BenchmarkItem.run_id == run_id).order_by(BenchmarkItem.id)).all()
        return {"run": _serialize_run(run), "items": [
            {"item_id": i.item_id, "request_id": i.request_id, "correct": i.correct, "detail": i.detail}
            for i in items]}


class RunIn(BaseModel):
    suite: str = Field(max_length=32)
    mode: Literal["auto", "ember_only", "escalate_only"]
    n_items: int = Field(ge=1)
    dataset_revision: str | None = None
    git_sha: str | None = None


class ItemIn(BaseModel):
    item_id: str
    request_id: str | None = None
    correct: bool | None = None
    detail: str | None = Field(None, max_length=4000)


class FinishIn(BaseModel):
    status: Literal["complete", "aborted"] = "complete"
    notes: str | None = None


@protected.post("/benchmarks")
def create_benchmark(request: Request, payload: RunIn) -> dict[str, Any]:
    with services(request).session_factory.begin() as s:
        run = BenchmarkRun(**payload.model_dump(), started_at=utcnow(), status="running")
        s.add(run)
        s.flush()
        return _serialize_run(run)


@protected.post("/benchmarks/{run_id}/items")
def add_benchmark_items(request: Request, run_id: int, items: list[ItemIn]) -> dict[str, Any]:
    with services(request).session_factory.begin() as s:
        if s.get(BenchmarkRun, run_id) is None:
            raise ApiError(404, "Benchmark run not found.", "not_found_error")
        s.add_all(BenchmarkItem(run_id=run_id, **i.model_dump()) for i in items)
    return {"added": len(items)}


def finalize_run(s: Session, run: BenchmarkRun, status: str, notes: str | None) -> None:
    """Metrics are computed server-side from the ledger, never taken from the client."""
    items = s.scalars(select(BenchmarkItem).where(BenchmarkItem.run_id == run.id)).all()
    req_ids = [i.request_id for i in items if i.request_id]
    reqs = s.scalars(select(RequestRow).where(RequestRow.id.in_(req_ids))).all() if req_ids else []
    graded = [i for i in items if i.correct is not None]
    correct = sum(1 for i in graded if i.correct)
    total_cost = sum(r.actual_cost_usd or 0.0 for r in reqs)
    routed = [r for r in reqs if r.route in ("ember", *ESCALATED)]
    run.accuracy = correct / len(graded) if graded else None
    run.total_cost_usd = total_cost
    run.cost_per_correct = total_cost / correct if correct else None
    run.escalation_rate = (sum(1 for r in routed if r.route in ESCALATED) / len(routed)) if routed else None
    run.p50_latency_ms = _p50([r.latency_ms for r in reqs if r.latency_ms is not None])
    run.finished_at = utcnow()
    run.status = status
    run.notes = notes
    if len(items) < run.n_items:
        run.notes = f"partial: {len(items)}/{run.n_items} items. " + (notes or "")


@protected.post("/benchmarks/{run_id}/finish")
def finish_benchmark(request: Request, run_id: int, payload: FinishIn) -> dict[str, Any]:
    with services(request).session_factory.begin() as s:
        run = s.get(BenchmarkRun, run_id)
        if run is None:
            raise ApiError(404, "Benchmark run not found.", "not_found_error")
        finalize_run(s, run, payload.status, payload.notes)
        return _serialize_run(run)


# ------------------------------------------------------------------ SSE

async def sse_stream(
    bus: EventBus, is_disconnected: Callable[[], Awaitable[bool]], hello: dict[str, Any],
    heartbeat: float = 15.0,
) -> AsyncGenerator[str]:
    q = bus.subscribe()
    try:
        yield f"event: hello\ndata: {json.dumps(hello)}\n\n"
        while not await is_disconnected():
            try:
                event = await asyncio.wait_for(q.get(), timeout=heartbeat)
            except TimeoutError:
                yield ": ping\n\n"
                continue
            yield f"event: {event['type']}\ndata: {json.dumps(event['data'])}\n\n"
    finally:
        bus.unsubscribe(q)


@router.get("/events")
async def events(request: Request, token: str | None = None) -> StreamingResponse:
    # EventSource can't set headers, so ?token= is accepted here (and only here).
    if not (admin_token_ok(token, request) or admin_token_ok(bearer_token(request), request)):
        raise ApiError(401, "Invalid admin token.", "authentication_error", "invalid_admin_token")
    svc = services(request)
    return StreamingResponse(
        sse_stream(svc.events, request.is_disconnected, {"budget": svc.budget.status().as_dict()}),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@protected.get("/whoami")
def whoami() -> JSONResponse:
    return JSONResponse({"ok": True})

