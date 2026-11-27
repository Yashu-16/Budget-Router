"""SQLite schema (spec section 7), plus a few honest-accounting columns:

- calls.cost_is_estimate: True when real usage was unavailable (timeout, client
  disconnect mid-stream) and the call was charged at its pre-flight upper bound.
- calls.reasoning_tokens: reasoning share of completion tokens, when reported.
- benchmark_runs.status / notes: lets aborted runs be recorded as partial.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    """Naive UTC (SQLite has no timezone type); serialized with a trailing Z."""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class RequestRow(Base):
    __tablename__ = "requests"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    api_key_hash: Mapped[str | None] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(16))
    route: Mapped[str | None] = mapped_column(String(24))
    check_name: Mapped[str | None] = mapped_column(String(32))
    check_passed: Mapped[bool | None] = mapped_column(Boolean)
    check_confidence: Mapped[float | None] = mapped_column(Float)
    check_reason: Mapped[str | None] = mapped_column(Text)
    actual_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    counterfactual_cost_usd: Mapped[float | None] = mapped_column(Float)
    counterfactual_is_estimate: Mapped[bool | None] = mapped_column(Boolean)
    saved_usd: Mapped[float | None] = mapped_column(Float)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    prompt_preview: Mapped[str | None] = mapped_column(Text)
    status_code: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), default="api")

    calls: Mapped[list[CallRow]] = relationship(back_populates="request", order_by="CallRow.id")


class CallRow(Base):
    __tablename__ = "calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(64))
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    cost_is_estimate: Mapped[bool] = mapped_column(Boolean, default=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    upstream_status: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    request: Mapped[RequestRow] = relationship(back_populates="calls")


class CacheEntry(Base):
    __tablename__ = "cache_entries"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    response_json: Mapped[str] = mapped_column(Text)
    route: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    suite: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(16))
    n_items: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    accuracy: Mapped[float | None] = mapped_column(Float)
    total_cost_usd: Mapped[float | None] = mapped_column(Float)
    cost_per_correct: Mapped[float | None] = mapped_column(Float)
    escalation_rate: Mapped[float | None] = mapped_column(Float)
    p50_latency_ms: Mapped[int | None] = mapped_column(Integer)
    dataset_revision: Mapped[str | None] = mapped_column(String(64))
    git_sha: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="running")
    notes: Mapped[str | None] = mapped_column(Text)

    items: Mapped[list[BenchmarkItem]] = relationship(back_populates="run")


class BenchmarkItem(Base):
    __tablename__ = "benchmark_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("benchmark_runs.id"), index=True)
    item_id: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(ForeignKey("requests.id"))
    correct: Mapped[bool | None] = mapped_column(Boolean)
    detail: Mapped[str | None] = mapped_column(Text)

    run: Mapped[BenchmarkRun] = relationship(back_populates="items")
