"""Demo mode: simulated upstream works through the real pipeline and stays out of the real ledger."""

import json
import random

import pytest
from fastapi.testclient import TestClient

from app.demo import SimulatedUpstream, fake_instance
from app.main import create_app
from app.settings import Settings
from tests.conftest import AUTH, make_settings

ADMIN = {"Authorization": "Bearer admin-token"}


def test_demo_mode_uses_its_own_database_by_default():
    assert Settings(_env_file=None, demo_mode=True).db_url.endswith("/data/demo.db")  # type: ignore[call-arg]
    assert Settings(_env_file=None).db_url.endswith("/data/router.db")  # type: ignore[call-arg]


def test_demo_app_serves_requests_without_network(tmp_path):
    app = create_app(make_settings(tmp_path, demo_mode=True, meta_api_key="", upstream_max_retries=3),
                     transport=SimulatedUpstream(latency=False))
    with TestClient(app) as c:
        for _ in range(5):
            r = c.post("/v1/chat/completions", headers={**AUTH, "X-Router-Cache": "off"},
                       json={"messages": [{"role": "user", "content": "Say hi."}]})
            assert r.status_code == 200
            assert r.headers["x-router-route"] in ("ember", "escalated")
            assert float(r.headers["x-router-cost-usd"]) > 0
        assert c.get("/admin/api/config", headers=ADMIN).json()["demo_mode"] is True


def test_fake_instances_satisfy_their_schema():
    from app.checks.json_schema import validate_instance

    schema = {"type": "object", "required": ["rating", "tags", "when"], "additionalProperties": False,
              "properties": {"rating": {"type": "integer", "minimum": 1, "maximum": 5},
                             "tags": {"type": "array", "items": {"type": "string"}},
                             "when": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}}}
    rng = random.Random(1)
    for _ in range(50):
        assert validate_instance(fake_instance(schema, rng), schema) is None
    json.dumps(fake_instance(schema, rng))


def test_seeder_refuses_a_non_demo_database(monkeypatch, tmp_path):
    import asyncio

    from app import demo

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'router.db').as_posix()}")
    with pytest.raises(SystemExit, match="refusing"):
        asyncio.run(demo.seed(days=1, n=1, reset=True, seed_value=1))
