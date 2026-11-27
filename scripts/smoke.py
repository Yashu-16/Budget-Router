"""`make smoke`: ONE real request through a running router (fraction of a cent).

Asserts the X-Router-* headers and that the ledger recorded the request with real tokens.

    uv run --python 3.12 --with httpx scripts/smoke.py [http://localhost:8080]
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def env(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].split("#", 1)[0].strip().split(",")[0]
    sys.exit(f"{name} not set")


def main() -> None:
    base = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080").rstrip("/")
    key, admin = env("ROUTER_API_KEYS"), env("ADMIN_TOKEN")
    body = {
        "model": "budget-router",
        "messages": [{"role": "user", "content": "Reply with exactly the word: pong"}],
        "max_tokens": 300,
    }
    with httpx.Client(timeout=120) as c:
        r = c.post(f"{base}/v1/chat/completions", json=body,
                   headers={"Authorization": f"Bearer {key}", "X-Router-Cache": "off"})
        print("status:", r.status_code)
        for h in ("route", "check", "cost-usd", "counterfactual-usd", "saved-usd", "request-id"):
            print(f"  x-router-{h}: {r.headers.get('x-router-' + h)}")
        if r.status_code != 200:
            sys.exit(f"FAIL: {r.text[:500]}")
        print("answer:", r.json()["choices"][0]["message"]["content"])
        assert r.headers["x-router-route"] in ("ember", "escalated"), "unexpected route"
        assert float(r.headers["x-router-cost-usd"]) > 0, "a real call must cost > $0"

        rid = r.headers["x-router-request-id"]
        detail = c.get(f"{base}/admin/api/requests/{rid}", headers={"Authorization": f"Bearer {admin}"})
        if detail.status_code == 404 and "Not Found" in detail.text:
            print("(admin API not available yet; skipped ledger check)")
            return
        detail.raise_for_status()
        calls = detail.json()["calls"]
        assert calls and calls[0]["prompt_tokens"] > 0 and calls[0]["completion_tokens"] > 0
        print(f"ledger: {len(calls)} call(s) recorded with real tokens. SMOKE OK")


if __name__ == "__main__":
    main()
