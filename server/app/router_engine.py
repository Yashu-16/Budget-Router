"""The core route -> check -> escalate pipeline (spec 6.1-6.4)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import anyio
import httpx

from app.budget import BudgetExceeded, BudgetGuard, BudgetUnavailable, Reservation
from app.cache import ResponseCache, cache_key, is_cacheable
from app.checks import json_schema, python_code, self_grade, structural, tool_calls
from app.checks.base import CheckResult
from app.events import EventBus
from app.ledger import Ledger, prompt_preview
from app.pricing import Pricing, Usage, requested_output_tokens
from app.settings import Settings
from app.upstream import UpstreamClient, UpstreamError

log = logging.getLogger(__name__)

MODES = ("auto", "ember_only", "escalate_only")
CHECKS = ("auto", "json", "python", "self_grade", "none")
SOURCES = ("api", "playground", "benchmark")
MAX_RETRIES = 2

RETRY_FEEDBACK = (
    "Your previous answer failed a check: {reason}. Think step by step and answer again, "
    "following every instruction and format requirement."
)


@dataclass
class RouterContext:
    mode: str = "auto"
    check: str = "auto"
    cache_header: str | None = None
    source: str = "api"
    api_key_hash: str | None = None


@dataclass
class EngineResult:
    request_id: str
    response: dict[str, Any]
    route: str
    check: CheckResult | None
    actual_usd: float
    counterfactual_usd: float | None
    counterfactual_is_estimate: bool
    saved_usd: float | None
    latency_ms: int
    steps: list[dict[str, Any]] = field(default_factory=list)

    def headers(self) -> dict[str, str]:
        h = {
            "X-Router-Request-Id": self.request_id,
            "X-Router-Route": self.route,
            "X-Router-Cost-USD": f"{self.actual_usd:.8f}",
            "X-Router-Check": self.check.header if self.check else "none:skipped",
        }
        if self.counterfactual_usd is not None:
            h["X-Router-Counterfactual-USD"] = f"{self.counterfactual_usd:.8f}"
            h["X-Router-Counterfactual-Estimate"] = "true" if self.counterfactual_is_estimate else "false"
        if self.saved_usd is not None:
            h["X-Router-Saved-USD"] = f"{self.saved_usd:.8f}"
        return h


@dataclass
class _Call:
    role: str
    model: str
    response: dict[str, Any]
    usage: Usage | None
    cost: float


class RouterError(Exception):
    """Wraps a failure after it has been written to the ledger."""

    def __init__(self, request_id: str, cause: Exception) -> None:
        self.request_id = request_id
        self.cause = cause
        super().__init__(str(cause))


class RouterEngine:
    def __init__(
        self,
        *,
        settings: Settings,
        pricing: Pricing,
        upstream: UpstreamClient,
        budget: BudgetGuard,
        ledger: Ledger,
        cache: ResponseCache,
        events: EventBus,
    ) -> None:
        self._s = settings
        self._pricing = pricing
        self._upstream = upstream
        self._budget = budget
        self._ledger = ledger
        self._cache = cache
        self._events = events

    # ------------------------------------------------------------------ helpers

    def prepare(self, body: dict[str, Any]) -> dict[str, Any]:
        """Client body -> upstream body. Every OpenAI field passes through untouched, except:
        `model` is chosen by the router, and a max_tokens cap is added when the client set none,
        so the pre-flight estimate is a true upper bound on what the call can cost."""
        prepared = {k: v for k, v in body.items() if k not in ("model", "stream", "stream_options")}
        if requested_output_tokens(prepared) is None:
            prepared["max_tokens"] = self._s.default_max_tokens
        return prepared

    async def _call(self, rid: str, role: str, model: str, body: dict[str, Any]) -> _Call:
        async with self._budget.reserve(model, body) as res:
            try:
                up = await self._upstream.chat(model, body)
            except UpstreamError as e:
                self._record_failed_call(rid, role, model, res, e.latency_ms, e.status, e.billed_unknown)
                raise
            except asyncio.CancelledError:
                # Request was cancelled mid-call; the upstream may still bill us -> charge the bound.
                self._record_failed_call(rid, role, model, res, None, None, True)
                raise
            usage = Usage.from_openai(up.data.get("usage"))
            if usage is None:
                cost, estimated = res.amount, True
            else:
                cost, estimated = self._pricing.cost(model, usage), False
            self._ledger.record_call(
                request_id=rid, role=role, model=model, usage=usage, cost_usd=cost,
                cost_is_estimate=estimated, latency_ms=up.latency_ms, upstream_status=up.status,
            )
        self._budget.after_spend()
        return _Call(role, model, up.data, usage, cost)

    def _record_failed_call(
        self, rid: str, role: str, model: str, res: Reservation,
        latency_ms: int | None, status: int | None, billed_unknown: bool,
    ) -> None:
        self._ledger.record_call(
            request_id=rid, role=role, model=model, usage=None,
            cost_usd=res.amount if billed_unknown else 0.0, cost_is_estimate=billed_unknown,
            latency_ms=latency_ms, upstream_status=status,
        )
        if billed_unknown:
            self._budget.after_spend()

    def _counterfactual(self, basis: _Call | None, body: dict[str, Any], real: bool) -> tuple[float, bool]:
        """What this request would have cost on COUNTERFACTUAL_MODEL alone."""
        cf_model = self._s.counterfactual
        if basis is not None and basis.usage is not None:
            if real and basis.model == cf_model:
                return basis.cost, False
            return self._pricing.cost(cf_model, basis.usage), True
        return self._budget.estimate(cf_model, body), True

    # ------------------------------------------------------------------ checks

    async def run_checks(self, rid: str, body: dict[str, Any], response: dict[str, Any], forced: str) -> CheckResult:
        """Cheapest first; the first applicable deterministic check is decisive."""
        s = structural.check(body, response)
        if not s.passed:
            return s
        if forced == "json":
            return json_schema.check(body, response, forced=True) or s
        if forced == "python":
            return python_code.check(body, response, forced=True) or s
        if forced == "self_grade":
            return await self._self_grade(rid, body, response)
        for deterministic in (json_schema.check, tool_calls.check, python_code.check):
            result = deterministic(body, response)
            if result is not None:
                return result
        return await self._self_grade(rid, body, response)

    async def _self_grade(self, rid: str, body: dict[str, Any], response: dict[str, Any]) -> CheckResult:
        grader_body = self_grade.build_grader_body(body, response, self._s.verifier_reasoning_effort)
        try:
            call = await self._call(rid, "verifier", self._s.ember_model, grader_body)
        except UpstreamError as e:
            return CheckResult(self_grade.NAME, False, reason=f"self-grade call failed (upstream {e.status})")
        return self_grade.parse_verdict(call.response, self._s.self_grade_threshold, call.cost)

    # ------------------------------------------------------------------ escalation

    async def _escalate(
        self, rid: str, body: dict[str, Any], primary: _Call, failed: CheckResult, forced: str
    ) -> tuple[_Call, str, CheckResult]:
        if self._s.escalation_strategy == "model":
            # Original request, unchanged, to the bigger model. Not re-checked (spec 6.3).
            esc = await self._call(rid, "escalation", self._s.escalation_model, body)
            return esc, "escalated", failed

        attempts: list[tuple[_Call, CheckResult]] = [(primary, failed)]
        for i in range(1, MAX_RETRIES + 1):
            last_reason = attempts[-1][1].reason
            retry_body = {
                **body,
                "messages": [
                    *body.get("messages", []),
                    {"role": "system", "content": RETRY_FEEDBACK.format(reason=last_reason)},
                ],
            }
            retry = await self._call(rid, "retry", self._s.ember_model, retry_body)
            result = await self.run_checks(rid, body, retry.response, forced)
            attempts.append((retry, result))
            if result.passed:
                note = CheckResult(failed.name, False, failed.confidence,
                                   f"{failed.reason} | retry {i} passed {result.name}", failed.cost_usd)
                return retry, "escalated", note

        ranked = max(
            enumerate(attempts),
            key=lambda ia: (ia[1][1].name != structural.NAME, ia[1][1].confidence or 0.0, ia[0]),
        )
        best_call, best_check = ranked[1]
        note = CheckResult(failed.name, False, best_check.confidence,
                           f"{failed.reason} | still failing after {MAX_RETRIES} retries: {attempts[-1][1].reason}",
                           failed.cost_usd)
        return best_call, "escalated_unresolved", note

    # ------------------------------------------------------------------ main entry

    async def handle(self, body: dict[str, Any], ctx: RouterContext) -> EngineResult:
        rid = uuid.uuid4().hex
        t0 = time.perf_counter()
        prepared = self.prepare(body)
        self._ledger.create_request(
            request_id=rid, mode=ctx.mode, source=ctx.source,
            api_key_hash=ctx.api_key_hash, preview=prompt_preview(body),
        )
        steps: list[dict[str, Any]] = []
        try:
            key = cache_key(body, mode=ctx.mode, check=ctx.check) if is_cacheable(body, ctx.cache_header) else None
            if key:
                hit = self._cache.get(key)
                if hit is not None:
                    return self._finish_cache_hit(rid, t0, hit[0], ctx)

            check: CheckResult | None = None
            unverified = False
            if ctx.mode == "escalate_only":
                final = await self._call(rid, "escalation", self._s.escalation_target, prepared)
                steps.append({"step": "escalation", "model": final.model, "cost_usd": final.cost})
                route, basis, real_cf = "escalated", final, True
            else:
                primary = await self._call(rid, "primary", self._s.ember_model, prepared)
                steps.append({"step": "primary", "model": primary.model, "cost_usd": primary.cost})
                final, route, basis, real_cf = primary, "ember", primary, False
                if ctx.mode == "auto" and ctx.check != "none":
                    try:
                        check = await self.run_checks(rid, body, primary.response, ctx.check)
                        steps.append({"step": "check", "name": check.name, "passed": check.passed,
                                      "reason": check.reason, "cost_usd": check.cost_usd})
                        if not check.passed:
                            final, route, check = await self._escalate(rid, prepared, primary, check, ctx.check)
                            steps.append({"step": "escalation", "model": final.model, "route": route,
                                          "cost_usd": final.cost})
                            if route == "escalated" and self._s.escalation_strategy == "model":
                                basis, real_cf = final, True
                    except BudgetExceeded as e:
                        # Ember's answer is already paid for: return it, clearly marked unverified.
                        check = CheckResult(
                            check.name if check else "budget", False,
                            reason=f"budget limit reached before verification/escalation ({e.limit:.2f} USD); "
                                   "returning Ember's answer unverified",
                        )
                        steps.append({"step": "budget_stop", "reason": check.reason})
                        final, route, basis, real_cf, unverified = primary, "ember", primary, False, True

            actual = self._ledger.request_cost(rid)
            cf, cf_est = self._counterfactual(basis, prepared, real_cf)
            latency = int((time.perf_counter() - t0) * 1000)
            saved = cf - actual
            self._ledger.finish_request(
                rid, route=route, status_code=200, latency_ms=latency,
                check_name=check.name if check else None,
                check_passed=check.passed if check else None,
                check_confidence=check.confidence if check else None,
                check_reason=check.reason if check else None,
                actual_cost_usd=actual, counterfactual_cost_usd=cf,
                counterfactual_is_estimate=cf_est, saved_usd=saved,
            )
            if key and route in ("ember", "escalated") and not unverified:
                self._cache.put(key, final.response, route)
            self._publish(rid)
            return EngineResult(rid, final.response, route, check, actual, cf, cf_est, saved, latency, steps)
        except (BudgetExceeded, BudgetUnavailable, UpstreamError) as e:
            self._fail(rid, t0, e)
            raise RouterError(rid, e) from e
        except Exception as e:
            log.exception("router pipeline failed")
            self._fail(rid, t0, e)
            raise RouterError(rid, e) from e

    def _finish_cache_hit(self, rid: str, t0: float, response: dict[str, Any], ctx: RouterContext) -> EngineResult:
        usage = Usage.from_openai(response.get("usage"))
        cf = self._pricing.cost(self._s.counterfactual, usage) if usage else None
        latency = int((time.perf_counter() - t0) * 1000)
        self._ledger.finish_request(
            rid, route="cache", status_code=200, latency_ms=latency, actual_cost_usd=0.0,
            counterfactual_cost_usd=cf, counterfactual_is_estimate=True, saved_usd=cf,
        )
        self._publish(rid)
        return EngineResult(rid, response, "cache", None, 0.0, cf, True, cf, latency,
                            [{"step": "cache", "cost_usd": 0.0}])

    def _fail(self, rid: str, t0: float, e: Exception) -> None:
        status = {BudgetExceeded: 402, BudgetUnavailable: 503}.get(type(e))
        message = str(e)
        if isinstance(e, UpstreamError):
            # Store the status the CLIENT received (see api/errors.py), plus the upstream detail.
            status = 502 if e.status in (401, 402, 403) or e.status >= 500 else e.status
            message = f"upstream {e.status} {e.error.get('code') or e.error.get('type') or ''}".strip()
        try:
            self._ledger.finish_request(
                rid, route="error", status_code=status or 500, error=message[:500],
                latency_ms=int((time.perf_counter() - t0) * 1000),
                actual_cost_usd=self._ledger.request_cost(rid),
            )
            self._publish(rid)
        except Exception:  # noqa: BLE001 - the DB itself may be what failed
            log.error("could not record failed request %s", rid)

    def _publish(self, rid: str) -> None:
        summary = self._ledger.summary(rid)
        if summary:
            self._events.publish("request_completed", summary)

    # ------------------------------------------------------------------ passthrough streaming

    async def open_passthrough(self, body: dict[str, Any], ctx: RouterContext) -> PassthroughStream:
        """stream=true with X-Router-Check: none -> relay upstream SSE as it arrives."""
        rid = uuid.uuid4().hex
        t0 = time.perf_counter()
        prepared = self.prepare(body)
        model = self._s.escalation_target if ctx.mode == "escalate_only" else self._s.ember_model
        route = "escalated" if ctx.mode == "escalate_only" else "ember"
        self._ledger.create_request(
            request_id=rid, mode=ctx.mode, source=ctx.source,
            api_key_hash=ctx.api_key_hash, preview=prompt_preview(body),
        )
        try:
            reservation = await self._budget.acquire(self._budget.estimate(model, prepared))
        except (BudgetExceeded, BudgetUnavailable) as e:
            self._fail(rid, t0, e)
            raise RouterError(rid, e) from e
        try:
            response = await self._upstream.open_stream(model, prepared)
        except UpstreamError as e:
            self._record_failed_call(rid, "primary", model, reservation, e.latency_ms, e.status, e.billed_unknown)
            self._budget.release(reservation)
            self._fail(rid, t0, e)
            raise RouterError(rid, e) from e
        client_wants_usage = bool((body.get("stream_options") or {}).get("include_usage"))
        return PassthroughStream(self, rid, t0, model, route, prepared, response, reservation, client_wants_usage)


class PassthroughStream:
    """Relays upstream SSE lines; finalize() is idempotent and always runs (even if the
    client disconnects before the first byte) so reservations never leak."""

    def __init__(
        self, engine: RouterEngine, rid: str, t0: float, model: str, route: str,
        body: dict[str, Any], response: httpx.Response, reservation: Reservation, client_wants_usage: bool,
    ) -> None:
        self.e, self.rid, self.t0, self.model, self.route = engine, rid, t0, model, route
        self.body, self.response, self.reservation = body, response, reservation
        self.client_wants_usage = client_wants_usage
        self.usage: Usage | None = None
        self.completed = False
        self._finalized = False

    @property
    def headers(self) -> dict[str, str]:
        return {"X-Router-Request-Id": self.rid, "X-Router-Route": self.route, "X-Router-Check": "none:skipped"}

    async def iterate(self) -> AsyncIterator[bytes]:
        try:
            async for line in self.response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    self.completed = True
                    yield b"data: [DONE]\n\n"
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    yield f"data: {payload}\n\n".encode()
                    continue
                if chunk.get("usage"):
                    self.usage = Usage.from_openai(chunk["usage"])
                    if not self.client_wants_usage:
                        if not chunk.get("choices"):
                            continue  # usage-only chunk the client never asked for
                        chunk.pop("usage", None)
                        payload = json.dumps(chunk)
                yield f"data: {payload}\n\n".encode()
        finally:
            await self.finalize()

    async def finalize(self) -> None:
        if self._finalized:
            return
        self._finalized = True
        e = self.e
        with anyio.CancelScope(shield=True):
            await self.response.aclose()
        latency = int((time.perf_counter() - self.t0) * 1000)
        try:
            if self.usage is not None:
                cost, estimated = e._pricing.cost(self.model, self.usage), False
            else:
                cost, estimated = self.reservation.amount, True  # no usage seen: charge the upper bound
            e._ledger.record_call(
                request_id=self.rid, role="primary" if self.route == "ember" else "escalation",
                model=self.model, usage=self.usage, cost_usd=cost, cost_is_estimate=estimated,
                latency_ms=latency, upstream_status=self.response.status_code,
            )
        finally:
            e._budget.release(self.reservation)
        basis = _Call("primary", self.model, {}, self.usage, cost)
        cf, cf_est = e._counterfactual(basis, self.body, real=True)
        e._ledger.finish_request(
            self.rid, route=self.route, status_code=200, latency_ms=latency,
            actual_cost_usd=cost, counterfactual_cost_usd=cf, counterfactual_is_estimate=cf_est,
            saved_usd=cf - cost,
            error=None if self.completed else "stream ended before [DONE] (client disconnect or upstream cut)",
        )
        e._budget.after_spend()
        e._publish(self.rid)
