"""Writes request and call rows. SUM(calls.cost_usd) is the budget's source of truth."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import CallRow, RequestRow, utcnow
from app.pricing import Usage

PREVIEW_CHARS = 300


def prompt_preview(body: dict[str, Any]) -> str:
    """First 300 chars of the last user message; the only prompt text ever stored."""
    for msg in reversed(body.get("messages") or []):
        if isinstance(msg, dict) and msg.get("role") == "user":
            return message_text(msg)[:PREVIEW_CHARS]
    return ""


def message_text(msg: dict[str, Any]) -> str:
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"
        )
    return ""


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="milliseconds") + "Z" if dt else None


def serialize_request(row: RequestRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "created_at": iso(row.created_at),
        "mode": row.mode,
        "route": row.route,
        "source": row.source,
        "check_name": row.check_name,
        "check_passed": row.check_passed,
        "check_confidence": row.check_confidence,
        "check_reason": row.check_reason,
        "actual_cost_usd": row.actual_cost_usd,
        "counterfactual_cost_usd": row.counterfactual_cost_usd,
        "counterfactual_is_estimate": row.counterfactual_is_estimate,
        "saved_usd": row.saved_usd,
        "latency_ms": row.latency_ms,
        "status_code": row.status_code,
        "error": row.error,
        "prompt_preview": row.prompt_preview,
    }


def serialize_call(c: CallRow) -> dict[str, Any]:
    return {
        "id": c.id,
        "role": c.role,
        "model": c.model,
        "prompt_tokens": c.prompt_tokens,
        "cached_tokens": c.cached_tokens,
        "completion_tokens": c.completion_tokens,
        "reasoning_tokens": c.reasoning_tokens,
        "cost_usd": c.cost_usd,
        "cost_is_estimate": c.cost_is_estimate,
        "latency_ms": c.latency_ms,
        "upstream_status": c.upstream_status,
        "created_at": iso(c.created_at),
    }


class Ledger:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def create_request(
        self, *, request_id: str, mode: str, source: str, api_key_hash: str | None, preview: str
    ) -> None:
        with self._sf.begin() as s:
            s.add(
                RequestRow(
                    id=request_id,
                    created_at=utcnow(),
                    mode=mode,
                    source=source,
                    api_key_hash=api_key_hash,
                    prompt_preview=preview,
                )
            )

    def record_call(
        self,
        *,
        request_id: str,
        role: str,
        model: str,
        usage: Usage | None,
        cost_usd: float,
        cost_is_estimate: bool,
        latency_ms: int | None,
        upstream_status: int | None,
    ) -> None:
        u = usage or Usage()
        with self._sf.begin() as s:
            s.add(
                CallRow(
                    request_id=request_id,
                    role=role,
                    model=model,
                    prompt_tokens=u.prompt_tokens,
                    cached_tokens=u.cached_tokens,
                    completion_tokens=u.completion_tokens,
                    reasoning_tokens=u.reasoning_tokens,
                    cost_usd=cost_usd,
                    cost_is_estimate=cost_is_estimate,
                    latency_ms=latency_ms,
                    upstream_status=upstream_status,
                    created_at=utcnow(),
                )
            )

    def finish_request(self, request_id: str, **fields: Any) -> None:
        with self._sf.begin() as s:
            row = s.get(RequestRow, request_id)
            if row is None:
                return
            for k, v in fields.items():
                setattr(row, k, v)

    def request_cost(self, request_id: str) -> float:
        with self._sf() as s:
            total = s.scalar(select(func.coalesce(func.sum(CallRow.cost_usd), 0.0)).where(
                CallRow.request_id == request_id
            ))
            return float(total or 0.0)

    def total_spent(self) -> float:
        with self._sf() as s:
            return float(s.scalar(select(func.coalesce(func.sum(CallRow.cost_usd), 0.0))) or 0.0)

    def summary(self, request_id: str) -> dict[str, Any] | None:
        with self._sf() as s:
            row = s.get(RequestRow, request_id)
            return serialize_request(row) if row else None

    def ping(self) -> None:
        with self._sf() as s:
            s.execute(text("SELECT 1"))
