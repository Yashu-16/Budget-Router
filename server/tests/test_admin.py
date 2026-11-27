import asyncio
import json

import pytest

from app.api.admin import sse_stream
from app.events import EventBus
from tests.conftest import AUTH, EMBER, SPARK, completion, grade, services
from tests.test_pipeline import JSON_REQ

ADMIN = {"Authorization": "Bearer admin-token"}


def test_admin_requires_token(client):
    assert client.get("/admin/api/stats").status_code == 401
    assert client.get("/admin/api/stats", headers=AUTH).status_code == 401  # router key is not admin
    assert client.get("/admin/api/events?token=wrong").status_code == 401


def test_stats_empty_state_has_no_made_up_numbers(client):
    s = client.get("/admin/api/stats", headers=ADMIN).json()
    assert s["requests"] == 0 and s["saved_usd"] == 0
    assert s["savings_pct"] is None and s["escalation_rate"] is None and s["p50_latency_ms"] is None
    assert s["top_failure_reasons"] == [] and s["budget"]["spent_usd"] == 0
    assert client.get("/admin/api/timeseries", headers=ADMIN).json()["points"] == []
    assert client.get("/admin/api/benchmarks", headers=ADMIN).json()["items"] == []


def test_stats_reflect_real_ledger(client, fake):
    fake.add(EMBER, completion('{"answer": 42}'))
    fake.add(EMBER, completion("nope"))
    fake.add(SPARK, completion('{"answer": 1}', model=SPARK))
    client.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH)          # ember
    client.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH)          # cache
    client.post("/v1/chat/completions", json={**JSON_REQ, "temperature": 0.3}, headers=AUTH)  # escalated

    s = client.get("/admin/api/stats", headers=ADMIN).json()
    assert s["requests"] == 3
    assert s["routes"] == {"ember": 1, "escalated": 1, "escalated_unresolved": 0, "cache": 1}
    assert s["escalation_rate"] == pytest.approx(0.5)
    assert s["cache_hit_rate"] == pytest.approx(1 / 3)
    assert s["actual_cost_usd"] == pytest.approx(services(client).ledger.total_spent())
    assert s["top_failure_reasons"][0]["check"] == "json_schema"
    assert s["spend_by_source"]["api"] == pytest.approx(s["actual_cost_usd"])

    pts = client.get("/admin/api/timeseries", headers=ADMIN).json()["points"]
    assert pts[-1]["cum_actual_usd"] == pytest.approx(s["actual_cost_usd"])
    assert pts[-1]["cum_counterfactual_usd"] == pytest.approx(s["counterfactual_cost_usd"])


def test_request_list_filters_and_detail_cost_math(client, fake):
    fake.add(EMBER, completion("nope", prompt=1000, completion_tokens=100, cached=400))
    fake.add(SPARK, completion('{"answer": 42}', model=SPARK))
    rid = client.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH).headers["x-router-request-id"]

    listing = client.get("/admin/api/requests?route=escalated", headers=ADMIN).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == rid
    assert client.get("/admin/api/requests?route=ember", headers=ADMIN).json()["total"] == 0

    d = client.get(f"/admin/api/requests/{rid}", headers=ADMIN).json()
    assert [c["role"] for c in d["calls"]] == ["primary", "escalation"]
    assert "600 in × $0.1 + 400 cached × $0.004 + 100 out × $0.5" in d["cost_math"][0]
    assert d["cost_math"][-1].startswith("saved = ")
    assert client.get("/admin/api/requests/nope", headers=ADMIN).status_code == 404


def test_config_exposes_pricing_but_no_secrets(client):
    body = client.get("/admin/api/config", headers=ADMIN).text
    cfg = json.loads(body)
    assert cfg["ember_model"] == EMBER and cfg["pricing"]["models"][EMBER]["input_per_mtok"] == 0.10
    for secret in ("sk-test-upstream", "admin-token", "test-key"):
        assert secret not in body


def test_playground_runs_real_pipeline_with_source(client, fake):
    fake.add(EMBER, completion("Paris."))
    fake.add(EMBER, grade(True, 0.95))
    r = client.post("/admin/api/playground", headers=ADMIN,
                    json={"prompt": "Capital of France?", "mode": "auto", "check": "auto"})
    assert r.status_code == 200
    p = r.json()
    assert p["route"] == "ember" and p["answer"] == "Paris." and p["check"]["name"] == "self_grade"
    assert [s["step"] for s in p["steps"]] == ["primary", "check"]
    assert client.get("/admin/api/requests?source=playground", headers=ADMIN).json()["total"] == 1


def test_playground_budget_error_is_402(make_client):
    c = make_client(budget_limit_usd=0.00001)
    r = c.post("/admin/api/playground", headers=ADMIN, json={"prompt": "hi"})
    assert r.status_code == 402 and r.json()["error"]["type"] == "budget_exceeded"


def test_benchmark_lifecycle_metrics_come_from_ledger(client, fake):
    run = client.post("/admin/api/benchmarks", headers=ADMIN,
                      json={"suite": "gsm8k", "mode": "auto", "n_items": 3}).json()
    fake.add(EMBER, completion('{"answer": 1}'))
    fake.add(EMBER, completion("bad"))
    fake.add(SPARK, completion('{"answer": 2}', model=SPARK))
    hdrs = {**AUTH, "X-Router-Source": "benchmark", "X-Router-Cache": "off"}
    r1 = client.post("/v1/chat/completions", json=JSON_REQ, headers=hdrs).headers["x-router-request-id"]
    r2 = client.post("/v1/chat/completions", json=JSON_REQ, headers=hdrs).headers["x-router-request-id"]
    client.post(f"/admin/api/benchmarks/{run['id']}/items", headers=ADMIN, json=[
        {"item_id": "0", "request_id": r1, "correct": True},
        {"item_id": "1", "request_id": r2, "correct": False},
    ])
    done = client.post(f"/admin/api/benchmarks/{run['id']}/finish", headers=ADMIN, json={"status": "aborted"}).json()
    assert done["accuracy"] == pytest.approx(0.5)
    assert done["escalation_rate"] == pytest.approx(0.5)
    assert done["total_cost_usd"] == pytest.approx(services(client).ledger.total_spent())
    assert done["cost_per_correct"] == pytest.approx(done["total_cost_usd"])
    assert done["status"] == "aborted" and done["notes"].startswith("partial: 2/3")
    stats = client.get("/admin/api/stats", headers=ADMIN).json()
    assert stats["spend_by_source"]["benchmark"] == pytest.approx(done["total_cost_usd"])


async def test_sse_stream_emits_hello_events_and_heartbeat():
    bus = EventBus()
    disconnected = False

    async def is_disconnected():
        return disconnected

    gen = sse_stream(bus, is_disconnected, {"budget": {"spent_usd": 0}}, heartbeat=0.05)
    assert (await gen.__anext__()).startswith("event: hello")
    assert (await gen.__anext__()) == ": ping\n\n"
    nxt = asyncio.ensure_future(gen.__anext__())
    await asyncio.sleep(0)
    bus.publish("request_completed", {"id": "abc"})
    msg = await nxt
    assert msg.startswith("event: request_completed") and '"abc"' in msg
    disconnected = True
    await gen.aclose()
    assert bus.subscriber_count == 0


def test_request_completed_event_published(client, fake):
    bus = services(client).events
    q = None

    async def sub():
        return bus.subscribe()

    q = client.portal.call(sub)  # type: ignore[attr-defined]
    fake.add(EMBER, completion("hi"))
    client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "x"}]},
                headers={**AUTH, "X-Router-Mode": "ember_only"})
    event = q.get_nowait()
    assert event["type"] == "request_completed" and event["data"]["route"] == "ember"
