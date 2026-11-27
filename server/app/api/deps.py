"""Shared request plumbing: services lookup, auth, body parsing, router context."""

from __future__ import annotations

import json
import math
from typing import TYPE_CHECKING, Any

from starlette.requests import Request

from app.api.errors import ApiError
from app.auth import bearer_token, constant_time_match, hash_key
from app.router_engine import CHECKS, MODES, RouterContext

if TYPE_CHECKING:
    from app.main import Services


def services(request: Request) -> Services:
    svc: Services = request.app.state.services
    return svc


def authenticate_router_key(request: Request) -> str:
    svc = services(request)
    keys = svc.settings.router_keys
    token = bearer_token(request)
    if not keys:
        raise ApiError(401, "No router keys are configured on the server (set ROUTER_API_KEYS).",
                       "authentication_error", "no_router_keys")
    if token is None or not constant_time_match(token, keys):
        raise ApiError(401, "Invalid router API key.", "authentication_error", "invalid_api_key")
    key_hash = hash_key(token)
    wait = svc.limiter.check(key_hash)
    if wait is not None:
        raise ApiError(429, "Router rate limit exceeded for this key.", "rate_limit_exceeded",
                       "router_rate_limited", {"Retry-After": str(math.ceil(wait) or 1)})
    return key_hash


def admin_token_ok(token: str | None, request: Request) -> bool:
    expected = services(request).settings.admin_token.get_secret_value()
    return bool(expected) and token is not None and constant_time_match(token, [expected])


async def read_json_body(request: Request, max_bytes: int) -> dict[str, Any]:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > max_bytes:
        raise ApiError(413, f"Request body exceeds {max_bytes} bytes.", "invalid_request_error", "body_too_large")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > max_bytes:
            raise ApiError(413, f"Request body exceeds {max_bytes} bytes.", "invalid_request_error",
                           "body_too_large")
    try:
        body = json.loads(raw or b"null")
    except json.JSONDecodeError as e:
        raise ApiError(400, f"Body is not valid JSON: {e.msg}", "invalid_request_error", "invalid_json") from e
    if not isinstance(body, dict):
        raise ApiError(400, "Body must be a JSON object.", "invalid_request_error", "invalid_body")
    return body


def validate_chat_body(body: dict[str, Any]) -> None:
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ApiError(400, "'messages' must be a non-empty array.", "invalid_request_error", "invalid_messages")
    for m in messages:
        if not isinstance(m, dict) or not isinstance(m.get("role"), str):
            raise ApiError(400, "Each message must be an object with a 'role'.", "invalid_request_error",
                           "invalid_messages")


def router_context(request: Request, key_hash: str | None, *, source: str | None = None) -> RouterContext:
    mode = (request.headers.get("x-router-mode") or "auto").lower()
    check = (request.headers.get("x-router-check") or "auto").lower()
    if mode not in MODES:
        raise ApiError(400, f"X-Router-Mode must be one of {', '.join(MODES)}.", "invalid_request_error")
    if check not in CHECKS:
        raise ApiError(400, f"X-Router-Check must be one of {', '.join(CHECKS)}.", "invalid_request_error")
    if source is None:
        source = (request.headers.get("x-router-source") or "api").lower()
        if source not in ("api", "benchmark"):
            raise ApiError(400, "X-Router-Source must be 'api' or 'benchmark'.", "invalid_request_error")
    return RouterContext(mode=mode, check=check, cache_header=request.headers.get("x-router-cache"),
                         source=source, api_key_hash=key_hash)
