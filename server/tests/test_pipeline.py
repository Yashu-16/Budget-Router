"""End-to-end routes through the HTTP API with a stubbed upstream."""

import json

import pytest
from sqlalchemy import select

from app.db.models import CallRow, RequestRow
from app.pricing import Usage
from tests.conftest import AUTH, EMBER, SPARK, completion, grade, services

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "number"}},
    "required": ["answer"],
    "additionalProperties": False,
}
JSON_REQ = {
    "model": "budget-router",
    "messages": [{"role": "user", "content": "What is 6*7? Reply in JSON."}],
    "response_format": {"type": "json_schema", "json_schema": {"name": "a", "schema": SCHEMA}},
    "temperature": 0,
}
PLAIN_REQ = {"model": "budget-router", "messages": [{"role": "user", "content": "Say hi."}], "temperature": 0.5}


def rows(client):
    with services(client).session_factory() as s:
        reqs = s.scalars(select(RequestRow).order_by(RequestRow.created_at)).all()
        calls = s.scalars(select(CallRow).order_by(CallRow.id)).all()
        return reqs, calls


def cost(model, prompt, completion_tokens, cached=0):
    from app.pricing import Pricing
    from app.settings import REPO_ROOT
    return Pricing.load(REPO_ROOT / "config" / "pricing.yaml").cost(model, Usage(prompt, cached, completion_tokens))


# auth / validation --------------------------------------------------------------

def test_requires_router_key(client):
    r = client.post("/v1/chat/completions", json=PLAIN_REQ)
    assert r.status_code == 401 and r.json()["error"]["type"] == "authentication_error"
    r = client.post("/v1/chat/completions", json=PLAIN_REQ, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_rejects_oversized_body(make_client):
    c = make_client(max_body_bytes=200)
    big = {"messages": [{"role": "user", "content": "x" * 500}]}
    assert c.post("/v1/chat/completions", json=big, headers=AUTH).status_code == 413


def test_rejects_bad_messages(client):
    r = client.post("/v1/chat/completions", json={"messages": []}, headers=AUTH)
    assert r.status_code == 400 and r.json()["error"]["type"] == "invalid_request_error"


def test_rate_limit_per_key(make_client, fake):
    c = make_client(rate_limit_per_minute=1)
    fake.add(EMBER, completion("hi"))
    hdrs = {**AUTH, "X-Router-Mode": "ember_only"}
    assert c.post("/v1/chat/completions", json=PLAIN_REQ, headers=hdrs).status_code == 200
    r = c.post("/v1/chat/completions", json=PLAIN_REQ, headers=hdrs)
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_models_endpoint(client):
    ids = [m["id"] for m in client.get("/v1/models", headers=AUTH).json()["data"]]
    assert ids[0] == "budget-router" and EMBER in ids and SPARK in ids


# routes -------------------------------------------------------------------------

def test_ember_passes_json_check(client, fake):
    fake.add(EMBER, completion('{"answer": 42}', prompt=120, completion_tokens=30, cached=20))
    r = client.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH)
    assert r.status_code == 200
    assert r.headers["x-router-route"] == "ember"
    assert r.headers["x-router-check"] == "json_schema:pass"
    assert fake.models_called() == [EMBER]

    actual = cost(EMBER, 120, 30, cached=20)
    counterfactual = cost(SPARK, 120, 30, cached=20)
    assert float(r.headers["x-router-cost-usd"]) == pytest.approx(actual, abs=1e-8)
    assert float(r.headers["x-router-counterfactual-usd"]) == pytest.approx(counterfactual, abs=1e-8)
    assert r.headers["x-router-counterfactual-estimate"] == "true"
    assert float(r.headers["x-router-saved-usd"]) == pytest.approx(counterfactual - actual, abs=1e-8)

    reqs, calls = rows(client)
    assert reqs[0].route == "ember" and reqs[0].check_passed is True
    assert reqs[0].prompt_preview == "What is 6*7? Reply in JSON."
    assert (calls[0].role, calls[0].prompt_tokens, calls[0].cached_tokens, calls[0].completion_tokens) == (
        "primary", 120, 20, 30)


def test_invalid_json_escalates_and_saved_can_be_negative(client, fake):
    fake.add(EMBER, completion("forty-two", prompt=100, completion_tokens=50))
    fake.add(SPARK, completion('{"answer": 42}', model=SPARK, prompt=100, completion_tokens=40))
    r = client.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH)
    assert r.status_code == 200
    assert r.headers["x-router-route"] == "escalated"
    assert r.headers["x-router-check"] == "json_schema:fail"
    assert r.json()["choices"][0]["message"]["content"] == '{"answer": 42}'
    assert fake.models_called() == [EMBER, SPARK]

    actual = cost(EMBER, 100, 50) + cost(SPARK, 100, 40)
    counterfactual = cost(SPARK, 100, 40)  # real usage of the escalation call
    assert float(r.headers["x-router-cost-usd"]) == pytest.approx(actual, abs=1e-8)
    assert r.headers["x-router-counterfactual-estimate"] == "false"
    assert float(r.headers["x-router-saved-usd"]) == pytest.approx(counterfactual - actual, abs=1e-8)
    assert float(r.headers["x-router-saved-usd"]) < 0

    reqs, calls = rows(client)
    assert [c.role for c in calls] == ["primary", "escalation"]
    assert reqs[0].check_reason and "not valid JSON" in reqs[0].check_reason


def test_self_grade_used_when_no_deterministic_check(client, fake):
    fake.add(EMBER, completion("Hi!"))
    fake.add(EMBER, grade(True, 0.92))
    r = client.post("/v1/chat/completions", json=PLAIN_REQ, headers=AUTH)
    assert r.headers["x-router-route"] == "ember"
    assert r.headers["x-router-check"] == "self_grade:pass"
    grader_req = fake.requests[1]
    assert grader_req["response_format"]["type"] == "json_schema"
    assert grader_req["reasoning_effort"] == "low"
    _, calls = rows(client)
    assert [c.role for c in calls] == ["primary", "verifier"]
    assert float(r.headers["x-router-cost-usd"]) == pytest.approx(cost(EMBER, 100, 20) + cost(EMBER, 300, 30),
                                                                   abs=1e-8)


def test_self_grade_failure_escalates(client, fake):
    fake.add(EMBER, completion("Bye."))
    fake.add(EMBER, grade(False, 0.9, "did not say hi"))
    fake.add(SPARK, completion("Hi!", model=SPARK))
    r = client.post("/v1/chat/completions", json=PLAIN_REQ, headers=AUTH)
    assert r.headers["x-router-route"] == "escalated"
    assert r.headers["x-router-check"] == "self_grade:fail"
    reqs, _ = rows(client)
    assert reqs[0].check_confidence == pytest.approx(0.9)


def test_forced_check_none_skips_checks(client, fake):
    fake.add(EMBER, completion("I can't help with that."))
    r = client.post("/v1/chat/completions", json=PLAIN_REQ, headers={**AUTH, "X-Router-Check": "none"})
    assert r.headers["x-router-route"] == "ember" and r.headers["x-router-check"] == "none:skipped"


def test_ember_only_mode(client, fake):
    fake.add(EMBER, completion("not json"))
    r = client.post("/v1/chat/completions", json=JSON_REQ, headers={**AUTH, "X-Router-Mode": "ember_only"})
    assert r.headers["x-router-route"] == "ember"
    assert fake.models_called() == [EMBER]


def test_escalate_only_mode_is_baseline(client, fake):
    fake.add(SPARK, completion('{"answer": 42}', model=SPARK))
    r = client.post("/v1/chat/completions", json=JSON_REQ, headers={**AUTH, "X-Router-Mode": "escalate_only"})
    assert r.headers["x-router-route"] == "escalated"
    assert fake.models_called() == [SPARK]
    assert float(r.headers["x-router-saved-usd"]) == pytest.approx(0, abs=1e-12)
    assert r.headers["x-router-counterfactual-estimate"] == "false"


def test_ember_retry_strategy_recovers(make_client, fake):
    c = make_client(escalation_strategy="ember_retry")
    fake.add(EMBER, completion("forty-two"))
    fake.add(EMBER, completion('{"answer": 42}'))
    r = c.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH)
    assert r.headers["x-router-route"] == "escalated"
    assert fake.models_called() == [EMBER, EMBER]
    feedback = fake.requests[1]["messages"][-1]
    assert feedback["role"] == "system" and "failed a check" in feedback["content"]
    _, calls = rows(c)
    assert [x.role for x in calls] == ["primary", "retry"]


def test_ember_retry_gives_up_after_two_retries(make_client, fake):
    c = make_client(escalation_strategy="ember_retry")
    for _ in range(3):
        fake.add(EMBER, completion("still not json"))
    r = c.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH)
    assert r.status_code == 200
    assert r.headers["x-router-route"] == "escalated_unresolved"
    assert len(fake.requests) == 3


def test_default_max_tokens_is_sent_upstream(client, fake):
    fake.add(EMBER, completion("hi"))
    client.post("/v1/chat/completions", json=PLAIN_REQ, headers={**AUTH, "X-Router-Mode": "ember_only"})
    assert fake.requests[0]["max_tokens"] == 4096
    assert fake.requests[0]["model"] == EMBER


# budget -----------------------------------------------------------------------

def test_budget_exceeded_returns_402_without_calling_upstream(make_client, fake):
    c = make_client(budget_limit_usd=0.0001)
    r = c.post("/v1/chat/completions", json=PLAIN_REQ, headers=AUTH)
    assert r.status_code == 402
    assert r.json()["error"]["type"] == "budget_exceeded"
    assert fake.requests == []
    reqs, calls = rows(c)
    assert reqs[0].route == "error" and reqs[0].status_code == 402 and calls == []
    assert services(c).budget.reserved == 0


def test_budget_stop_after_primary_returns_unverified_ember(make_client, fake):
    # Enough for the capped Ember call, not for the Spark escalation estimate.
    req = {**JSON_REQ, "max_tokens": 100}
    c = make_client(budget_limit_usd=0.0002)
    fake.add(EMBER, completion("forty-two", prompt=50, completion_tokens=10))
    r = c.post("/v1/chat/completions", json=req, headers=AUTH)
    assert r.status_code == 200
    assert r.headers["x-router-route"] == "ember"
    assert fake.models_called() == [EMBER]
    reqs, _ = rows(c)
    assert "unverified" in reqs[0].check_reason


# cache ------------------------------------------------------------------------

def test_repeat_temperature_zero_request_hits_cache(client, fake):
    fake.add(EMBER, completion('{"answer": 42}'))
    first = client.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH)
    second = client.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH)
    assert first.headers["x-router-route"] == "ember"
    assert second.headers["x-router-route"] == "cache"
    assert float(second.headers["x-router-cost-usd"]) == 0
    assert float(second.headers["x-router-saved-usd"]) > 0
    assert second.json() == first.json()
    assert len(fake.requests) == 1


def test_cache_off_header_and_nonzero_temperature_bypass_cache(client, fake):
    for _ in range(2):
        fake.add(EMBER, completion('{"answer": 42}'))
    hdrs = {**AUTH, "X-Router-Cache": "off"}
    client.post("/v1/chat/completions", json=JSON_REQ, headers=hdrs)
    r = client.post("/v1/chat/completions", json=JSON_REQ, headers=hdrs)
    assert r.headers["x-router-route"] == "ember" and len(fake.requests) == 2


def test_cache_is_partitioned_by_mode(client, fake):
    fake.add(EMBER, completion('{"answer": 42}'))
    fake.add(SPARK, completion('{"answer": 42}', model=SPARK))
    client.post("/v1/chat/completions", json=JSON_REQ, headers=AUTH)
    r = client.post("/v1/chat/completions", json=JSON_REQ, headers={**AUTH, "X-Router-Mode": "escalate_only"})
    assert r.headers["x-router-route"] == "escalated"


def test_cache_key_ignores_transport_fields():
    from app.cache import cache_key
    a = cache_key({**JSON_REQ, "stream": True, "model": "x"}, mode="auto", check="auto")
    b = cache_key(JSON_REQ, mode="auto", check="auto")
    c = cache_key({**JSON_REQ, "max_tokens": 5}, mode="auto", check="auto")
    assert a == b != c


# streaming --------------------------------------------------------------------

def _sse_events(text):
    return [line[6:] for line in text.splitlines() if line.startswith("data: ")]


def test_stream_with_checks_is_buffered_and_reemitted(client, fake):
    content = '{"answer": 42}'
    fake.add(EMBER, completion(content))
    req = {**JSON_REQ, "stream": True, "stream_options": {"include_usage": True}}
    with client.stream("POST", "/v1/chat/completions", json=req, headers=AUTH) as r:
        assert r.headers["x-router-route"] == "ember"
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _sse_events(r.read().decode())
    assert events[-1] == "[DONE]"
    chunks = [json.loads(e) for e in events[:-1]]
    assert all(c["object"] == "chat.completion.chunk" for c in chunks)
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c["choices"])
    assert text == content
    assert [c["choices"][0]["finish_reason"] for c in chunks if c["choices"]][-1] == "stop"
    assert chunks[-1]["usage"]["prompt_tokens"] == 100
    assert fake.requests[0]["stream"] is False


def test_stream_passthrough_when_checks_disabled(client, fake):
    def chunk(delta, finish=None):
        return {"id": "x", "object": "chat.completion.chunk", "model": EMBER,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    usage = {"id": "x", "object": "chat.completion.chunk", "model": EMBER, "choices": [],
             "usage": {"prompt_tokens": 11, "completion_tokens": 3}}
    sse = "".join(f"data: {json.dumps(e)}\n\n" for e in [
        chunk({"role": "assistant", "content": ""}), chunk({"content": "Hi"}), chunk({}, "stop"), usage
    ]) + "data: [DONE]\n\n"
    fake.add(EMBER, text=sse, headers={"content-type": "text/event-stream"})

    req = {**PLAIN_REQ, "stream": True}
    with client.stream("POST", "/v1/chat/completions", json=req, headers={**AUTH, "X-Router-Check": "none"}) as r:
        events = _sse_events(r.read().decode())
    assert events[-1] == "[DONE]"
    assert not any('"usage"' in e for e in events)  # client didn't ask for usage
    assert fake.requests[0]["stream"] is True
    assert fake.requests[0]["stream_options"] == {"include_usage": True}

    reqs, calls = rows(client)
    assert calls[0].prompt_tokens == 11 and calls[0].completion_tokens == 3 and not calls[0].cost_is_estimate
    assert reqs[0].route == "ember" and reqs[0].error is None
    assert services(client).budget.reserved == 0


# upstream errors -------------------------------------------------------------------

def test_upstream_400_is_passed_through(client, fake):
    fake.add(EMBER, {"error": {"message": "n > 1 is not supported", "type": "invalid_request_error"}}, status=400)
    r = client.post("/v1/chat/completions", json={**PLAIN_REQ, "n": 2}, headers=AUTH)
    assert r.status_code == 400 and "n > 1" in r.json()["error"]["message"]
    reqs, calls = rows(client)
    assert reqs[0].route == "error" and calls[0].cost_usd == 0


def test_upstream_billing_error_is_not_leaked(client, fake):
    fake.add(EMBER, {"error": {"code": "billing_not_configured", "type": "billing_error",
                               "message": "go here: https://dev.meta.ai/billing/?team_id=123"}}, status=402)
    r = client.post("/v1/chat/completions", json=PLAIN_REQ, headers=AUTH)
    assert r.status_code == 502
    assert "team_id" not in r.text and r.json()["error"]["code"] == "upstream_account_error"


def test_upstream_429_is_retried(client, fake):
    fake.add(EMBER, {"error": {"message": "slow down"}}, status=429, headers={"Retry-After": "0"})
    fake.add(EMBER, completion("hi"))
    r = client.post("/v1/chat/completions", json=PLAIN_REQ, headers={**AUTH, "X-Router-Mode": "ember_only"})
    assert r.status_code == 200 and len(fake.requests) == 2


def test_healthz(client):
    body = client.get("/healthz").json()
    assert body["status"] == "ok" and body["budget"]["limit_usd"] == 10.0
