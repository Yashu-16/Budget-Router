"""OpenAI-shaped errors: {"error": {"message", "type", "param", "code"}}."""

from __future__ import annotations

import logging
from typing import Any

from fastapi.responses import JSONResponse

from app.budget import BudgetExceeded, BudgetUnavailable
from app.router_engine import RouterError
from app.upstream import UpstreamError

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self, status: int, message: str, type_: str, code: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status, self.message, self.type, self.code = status, message, type_, code
        self.headers = headers or {}
        super().__init__(message)

    def response(self) -> JSONResponse:
        body: dict[str, Any] = {
            "error": {"message": self.message, "type": self.type, "param": None, "code": self.code}
        }
        return JSONResponse(body, status_code=self.status, headers=self.headers)


def from_router_error(err: RouterError) -> ApiError:
    headers = {"X-Router-Request-Id": err.request_id, "X-Router-Route": "error"}
    cause = err.cause
    if isinstance(cause, BudgetExceeded):
        return ApiError(402, str(cause), "budget_exceeded", "budget_exceeded", headers)
    if isinstance(cause, BudgetUnavailable):
        return ApiError(503, "Spend ledger unavailable; refusing to call upstream without a budget check.",
                        "service_unavailable", "budget_unavailable", headers)
    if isinstance(cause, UpstreamError):
        upstream = cause.error
        if cause.status in (401, 402, 403):
            # The router's own Meta account has a problem (key, billing, access). Don't leak
            # account details (team ids, billing links) to API clients; log them for the operator.
            log.error("upstream account error %s: type=%s code=%s", cause.status,
                      upstream.get("type"), upstream.get("code"))
            return ApiError(502, f"Upstream account error ({upstream.get('code') or cause.status}). "
                            "The router operator needs to fix the Meta Model API account.",
                            "upstream_error", "upstream_account_error", headers)
        if cause.status == 429:
            return ApiError(429, "Upstream rate limit reached; retry later.", "rate_limit_exceeded",
                            "upstream_rate_limited", headers)
        if 400 <= cause.status < 500:
            return ApiError(cause.status, str(upstream.get("message") or "invalid request"),
                            str(upstream.get("type") or "invalid_request_error"), upstream.get("code"), headers)
        return ApiError(502, str(upstream.get("message") or f"upstream error {cause.status}"),
                        "upstream_error", "upstream_error", headers)
    return ApiError(500, "Internal router error.", "server_error", None, headers)
