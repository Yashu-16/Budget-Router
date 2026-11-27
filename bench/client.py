"""Talks to a running router: chat calls go through /v1 (source=benchmark) so they hit the
same ledger and budget as everything else; run bookkeeping goes through /admin/api."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]


def env(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name].split(",")[0].strip()
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{name}="):
                value = line.split("=", 1)[1].split("#", 1)[0].strip().split(",")[0]
                if value:
                    return value
    raise SystemExit(f"{name} is not set (env or .env)")


class Router:
    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0))
        self.key = env("ROUTER_API_KEYS")
        self.admin = env("ADMIN_TOKEN")

    async def aclose(self) -> None:
        await self.http.aclose()

    async def chat(self, body: dict[str, Any], mode: str) -> httpx.Response:
        return await self.http.post(
            f"{self.base}/v1/chat/completions",
            json={"model": "budget-router", **body},
            headers={
                "Authorization": f"Bearer {self.key}",
                "X-Router-Mode": mode,
                "X-Router-Source": "benchmark",
                "X-Router-Cache": "off",  # every item must be a real, fresh call
            },
        )

    async def admin_get(self, path: str) -> Any:
        r = await self.http.get(f"{self.base}/admin/api{path}", headers={"Authorization": f"Bearer {self.admin}"})
        r.raise_for_status()
        return r.json()

    async def admin_post(self, path: str, payload: Any) -> Any:
        r = await self.http.post(f"{self.base}/admin/api{path}", json=payload,
                                 headers={"Authorization": f"Bearer {self.admin}"})
        r.raise_for_status()
        return r.json()
