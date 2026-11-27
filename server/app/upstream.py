"""Async client for the Meta Model API (OpenAI-compatible Chat Completions).

Retries 429/5xx and connection failures (max 3, exponential backoff with jitter,
honouring Retry-After). A read timeout is NOT retried: the upstream may already
have generated (and billed) tokens, so the caller charges the pre-flight upper bound.
The API key lives only in the client's default headers and is never logged.
"""

from __future__ import annotations

import asyncio
import email.utils
import logging
import random
import time
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}


class UpstreamError(Exception):
    def __init__(self, status: int, body: Any, latency_ms: int, *, billed_unknown: bool = False) -> None:
        self.status = status
        self.body = body
        self.latency_ms = latency_ms
        self.billed_unknown = billed_unknown
        super().__init__(f"upstream returned {status}")

    @property
    def error(self) -> dict[str, Any]:
        if isinstance(self.body, dict) and isinstance(self.body.get("error"), dict):
            return dict(self.body["error"])
        return {"message": str(self.body)[:500]}


@dataclass
class UpstreamResponse:
    status: int
    data: dict[str, Any]
    latency_ms: int


def _retry_after(response: httpx.Response | None, attempt: int) -> float:
    backoff = min(0.5 * 2.0**attempt, 20.0) + random.uniform(0, 0.25)
    if response is None:
        return backoff
    value = response.headers.get("retry-after")
    if not value:
        return backoff
    try:
        return max(float(value), backoff)
    except ValueError:
        parsed = email.utils.parsedate_to_datetime(value)
        return max(parsed.timestamp() - time.time(), backoff) if parsed else backoff


def _json_or_text(r: httpx.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        return r.text[:2000]


class UpstreamClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 60.0,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.max_retries = max_retries
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            timeout=httpx.Timeout(timeout, connect=10.0),
            headers={"Authorization": f"Bearer {api_key}"},
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def list_models(self) -> list[str]:
        r = await self._client.get("models")
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]

    async def _send(self, request: httpx.Request, *, stream: bool, t0: float) -> httpx.Response:
        attempt = 0
        while True:
            try:
                response = await self._client.send(request, stream=stream)
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
                # Never reached the model: safe to retry, nothing billed.
                if attempt < self.max_retries:
                    await asyncio.sleep(_retry_after(None, attempt))
                    attempt += 1
                    continue
                raise UpstreamError(502, {"error": {"message": f"upstream unreachable: {type(e).__name__}"}},
                                    _ms(t0)) from e
            except httpx.TimeoutException as e:
                raise UpstreamError(504, {"error": {"message": "upstream timed out"}}, _ms(t0),
                                    billed_unknown=True) from e
            except httpx.TransportError as e:
                raise UpstreamError(502, {"error": {"message": f"upstream transport error: {type(e).__name__}"}},
                                    _ms(t0), billed_unknown=True) from e

            if response.status_code in RETRY_STATUSES and attempt < self.max_retries:
                delay = _retry_after(response, attempt)
                await response.aclose()
                log.info("upstream %s, retrying in %.2fs", response.status_code, delay)
                await asyncio.sleep(delay)
                attempt += 1
                continue
            if response.status_code >= 400:
                if stream:
                    await response.aread()
                    await response.aclose()
                raise UpstreamError(response.status_code, _json_or_text(response), _ms(t0))
            return response

    async def chat(self, model: str, body: dict[str, Any]) -> UpstreamResponse:
        payload = {**body, "model": model, "stream": False}
        payload.pop("stream_options", None)
        t0 = time.perf_counter()
        request = self._client.build_request("POST", "chat/completions", json=payload)
        response = await self._send(request, stream=False, t0=t0)
        latency = _ms(t0)
        data = response.json()
        usage = data.get("usage") or {}
        log.info(
            "upstream model=%s status=%s latency_ms=%s prompt=%s completion=%s",
            model, response.status_code, latency, usage.get("prompt_tokens"), usage.get("completion_tokens"),
        )
        return UpstreamResponse(response.status_code, data, latency)

    async def open_stream(self, model: str, body: dict[str, Any]) -> httpx.Response:
        """Opens a streaming completion; always asks for the final usage chunk."""
        payload = {**body, "model": model, "stream": True,
                   "stream_options": {**(body.get("stream_options") or {}), "include_usage": True}}
        t0 = time.perf_counter()
        request = self._client.build_request("POST", "chat/completions", json=payload)
        return await self._send(request, stream=True, t0=t0)


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)
