import asyncio

import pytest

from app.budget import BudgetExceeded, BudgetGuard, BudgetUnavailable
from app.db.session import make_engine, make_session_factory, upgrade_to_head
from app.events import EventBus
from app.ledger import Ledger
from app.pricing import Pricing, Usage
from tests.conftest import make_settings


def _guard(tmp_path, **overrides):
    s = make_settings(tmp_path, **overrides)
    upgrade_to_head(s.db_url)
    ledger = Ledger(make_session_factory(make_engine(s.db_url)))
    events = EventBus()
    return BudgetGuard(ledger, Pricing.load(s.pricing_file), s, events), ledger, events


BODY = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 1000}


def test_estimate_uses_max_tokens_and_default(tmp_path):
    guard, *_ = _guard(tmp_path)
    with_cap = guard.estimate("muse-ember-1.0", BODY)
    assert with_cap == pytest.approx((guard_prompt(BODY) * 0.10 + 1000 * 0.50) / 1e6)
    no_cap = guard.estimate("muse-ember-1.0", {"messages": BODY["messages"]})
    assert no_cap > with_cap  # falls back to DEFAULT_MAX_TOKENS (4096)


def guard_prompt(body):
    from app.pricing import estimate_prompt_tokens
    return estimate_prompt_tokens(body)


async def test_rejects_when_estimate_would_exceed_limit(tmp_path):
    guard, *_ = _guard(tmp_path, budget_limit_usd=0.0001)
    with pytest.raises(BudgetExceeded):
        await guard.acquire(guard.estimate("muse-spark-1.3", BODY))


async def test_concurrent_reservations_cannot_jointly_overspend(tmp_path):
    guard, *_ = _guard(tmp_path, budget_limit_usd=1.0)

    async def try_reserve():
        try:
            return await guard.acquire(0.6)
        except BudgetExceeded:
            return None

    results = await asyncio.gather(*[try_reserve() for _ in range(5)])
    assert sum(r is not None for r in results) == 1
    assert guard.reserved == pytest.approx(0.6)
    for r in results:
        if r:
            guard.release(r)
            guard.release(r)  # idempotent
    assert guard.reserved == 0


async def test_recorded_spend_counts_against_limit(tmp_path):
    guard, ledger, _ = _guard(tmp_path, budget_limit_usd=1.0)
    ledger.create_request(request_id="r1", mode="auto", source="api", api_key_hash=None, preview="")
    ledger.record_call(request_id="r1", role="primary", model="muse-ember-1.0", usage=Usage(1, 0, 1),
                       cost_usd=0.95, cost_is_estimate=False, latency_ms=1, upstream_status=200)
    await guard.acquire(0.04)
    with pytest.raises(BudgetExceeded):
        await guard.acquire(0.02)


async def test_fails_closed_when_ledger_is_unavailable(tmp_path):
    guard, ledger, _ = _guard(tmp_path)

    def boom():
        raise RuntimeError("db down")

    ledger.total_spent = boom  # type: ignore[method-assign]
    with pytest.raises(BudgetUnavailable):
        await guard.acquire(0.01)


async def test_budget_warning_emitted_once(tmp_path):
    guard, ledger, events = _guard(tmp_path, budget_limit_usd=1.0)
    q = events.subscribe()
    ledger.create_request(request_id="r1", mode="auto", source="api", api_key_hash=None, preview="")
    ledger.record_call(request_id="r1", role="primary", model="muse-ember-1.0", usage=None,
                       cost_usd=0.85, cost_is_estimate=False, latency_ms=1, upstream_status=200)
    guard.after_spend()
    guard.after_spend()
    assert q.qsize() == 1
    assert q.get_nowait()["type"] == "budget_warning"


def test_dev_limit_caps_total_limit(tmp_path):
    guard, *_ = _guard(tmp_path, app_env="development", budget_limit_usd=10, dev_spend_limit_usd=2)
    assert guard.limit == 2
