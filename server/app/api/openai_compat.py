"""POST /v1/chat/completions and GET /v1/models."""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import anyio
from fastapi import APIRouter
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.types import Receive, Scope, Send

from app.api.deps import authenticate_router_key, read_json_body, router_context, services, validate_chat_body
from app.api.errors import from_router_error
from app.router_engine import RouterError

router = APIRouter()


class GuardedStreamingResponse(StreamingResponse):
    """Runs `on_close` no matter how the response ends, including a client that
    disconnects before the body iterator ever starts."""

    def __init__(self, content: AsyncIterator[bytes], *, on_close: Callable[[], Awaitable[None]],
                 **kwargs: Any) -> None:
        super().__init__(content, **kwargs)
        self._on_close = on_close

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self._on_close()


def _pieces(text: str, size: int = 48) -> list[str]:
    """Split on whitespace boundaries into ~size-char deltas."""
    tokens = re.findall(r"\S+\s*|\s+", text)
    out, cur = [], ""
    for t in tokens:
        if cur and len(cur) + len(t) > size:
            out.append(cur)
            cur = ""
        cur += t
    if cur:
        out.append(cur)
    return out


def completion_to_chunks(resp: dict[str, Any], include_usage: bool) -> list[dict[str, Any]]:
    """Re-emit a buffered (already checked) completion as chat.completion.chunk objects."""
    base = {
        "id": resp.get("id") or "chatcmpl-router",
        "object": "chat.completion.chunk",
        "created": resp.get("created") or int(time.time()),
        "model": resp.get("model"),
    }
    chunks: list[dict[str, Any]] = []

    def delta(index: int, d: dict[str, Any], finish: str | None = None) -> None:
        chunks.append({**base, "choices": [{"index": index, "delta": d, "finish_reason": finish}]})

    for choice in resp.get("choices") or []:
        idx = choice.get("index", 0)
        msg = choice.get("message") or {}
        delta(idx, {"role": msg.get("role") or "assistant", "content": ""})
        for piece in _pieces(msg.get("content") or ""):
            delta(idx, {"content": piece})
        if msg.get("tool_calls"):
            delta(idx, {"tool_calls": [{"index": i, **tc} for i, tc in enumerate(msg["tool_calls"])]})
        delta(idx, {}, choice.get("finish_reason") or "stop")
    if include_usage and resp.get("usage"):
        chunks.append({**base, "choices": [], "usage": resp["usage"]})
    return chunks


async def _sse(chunks: list[dict[str, Any]]) -> AsyncIterator[bytes]:
    for c in chunks:
        yield f"data: {json.dumps(c, ensure_ascii=False)}\n\n".encode()
    yield b"data: [DONE]\n\n"


@router.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    svc = services(request)
    key_hash = authenticate_router_key(request)
    body = await read_json_body(request, svc.settings.max_body_bytes)
    validate_chat_body(body)
    ctx = router_context(request, key_hash)
    stream = bool(body.get("stream"))

    try:
        if stream and ctx.check == "none":
            ps = await svc.engine.open_passthrough(body, ctx)
            return GuardedStreamingResponse(ps.iterate(), on_close=ps.finalize,
                                            media_type="text/event-stream", headers=ps.headers)
        result = await svc.engine.handle(body, ctx)
    except RouterError as err:
        raise from_router_error(err) from err

    headers = result.headers()
    if stream:
        include_usage = bool((body.get("stream_options") or {}).get("include_usage"))
        return StreamingResponse(_sse(completion_to_chunks(result.response, include_usage)),
                                 media_type="text/event-stream", headers=headers)
    return JSONResponse(result.response, headers=headers)


@router.get("/v1/models")
async def list_models(request: Request) -> JSONResponse:
    authenticate_router_key(request)
    s = services(request).settings
    now = int(time.time())
    ids = ["budget-router", *[m for m in s.configured_models]]
    return JSONResponse({
        "object": "list",
        "data": [{"id": i, "object": "model", "created": now, "owned_by": "budget-router" if i == "budget-router"
                  else "meta"} for i in ids],
    })
