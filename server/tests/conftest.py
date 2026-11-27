"""Test fixtures. The upstream Meta API is stubbed with respx HERE ONLY (spec 1.1):
the running app always talks to the real API."""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings

BASE = "https://upstream.test/v1"
EMBER = "muse-ember-1.0"
SPARK = "muse-spark-1.3"
AUTH = {"Authorization": "Bearer test-key"}


def completion(
    content: str | None = "Hello there.",
    *,
    model: str = EMBER,
    finish: str = "stop",
    prompt: int = 100,
    completion_tokens: int = 20,
    cached: int = 0,
    tool_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 1_700_000_000,
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt + completion_tokens,
            "prompt_tokens_details": {"cached_tokens": cached},
        },
    }


def grade(passed: bool, confidence: float = 0.9, reason: str = "fine") -> dict[str, Any]:
    return completion(json.dumps({"pass": passed, "confidence": confidence, "reason": reason}),
                      prompt=300, completion_tokens=30)


class FakeUpstream:
    """Queues responses per model and records every request body sent upstream."""

    def __init__(self) -> None:
        self.router = respx.MockRouter(base_url=BASE, assert_all_called=False)
        self.queues: dict[str, deque[httpx.Response]] = defaultdict(deque)
        self.requests: list[dict[str, Any]] = []
        self.router.post("/chat/completions").mock(side_effect=self._handle)
        self.router.get("/models").mock(return_value=httpx.Response(200, json={"data": [{"id": EMBER}]}))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        q = self.queues[body["model"]]
        if not q:
            raise AssertionError(f"unexpected upstream call to {body['model']}")
        return q.popleft()

    def add(self, model: str, data: dict[str, Any] | None = None, *, status: int = 200,
            headers: dict[str, str] | None = None, text: str | None = None) -> None:
        if text is not None:
            self.queues[model].append(httpx.Response(status, text=text, headers=headers))
        else:
            self.queues[model].append(httpx.Response(status, json=data, headers=headers))

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.router.async_handler)

    def models_called(self) -> list[str]:
        return [r["model"] for r in self.requests]


def make_settings(tmp_path: Any, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "meta_api_key": "sk-test-upstream",
        "meta_base_url": BASE,
        "router_api_keys": "test-key,second-key",
        "admin_token": "admin-token",
        "database_url": f"sqlite:///{(tmp_path / 'router.db').as_posix()}",
        "app_env": "test",
        "budget_limit_usd": 10.0,
        "upstream_max_retries": 1,
        "rate_limit_per_minute": 1000,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.fixture
def fake() -> FakeUpstream:
    return FakeUpstream()


@pytest.fixture
def make_client(tmp_path: Any, fake: FakeUpstream) -> Iterator[Any]:
    clients: list[TestClient] = []

    def _make(**overrides: Any) -> TestClient:
        app = create_app(make_settings(tmp_path, **overrides), transport=fake.transport)
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        return c

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


@pytest.fixture
def client(make_client: Any) -> TestClient:
    c: TestClient = make_client()
    return c


def services(client: TestClient) -> Any:
    return client.app.state.services  # type: ignore[attr-defined]
