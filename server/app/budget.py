"""Budget guard (spec 6.6).

spent (all-time SUM of call costs in the DB) + in-flight reservations + this call's
pre-flight estimate must stay within the limit, or the call is refused with 402.
If the DB can't be read the guard fails closed: no upstream call without a check.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from app.events import EventBus
from app.ledger import Ledger
from app.pricing import Pricing, Usage, estimate_prompt_tokens, requested_output_tokens
from app.settings import Settings

log = logging.getLogger(__name__)


class BudgetExceeded(Exception):
    def __init__(self, *, spent: float, reserved: float, estimate: float, limit: float) -> None:
        self.spent, self.reserved, self.estimate, self.limit = spent, reserved, estimate, limit
        super().__init__(
            f"Budget exceeded: spent ${spent:.6f} + in-flight ${reserved:.6f} + this call "
            f"(est. ${estimate:.6f}) would pass the ${limit:.2f} limit."
        )


class BudgetUnavailable(Exception):
    """The spend ledger could not be read; refuse rather than call upstream blind."""


@dataclass
class Reservation:
    amount: float
    released: bool = False


@dataclass(frozen=True)
class BudgetStatus:
    spent_usd: float
    reserved_usd: float
    limit_usd: float
    remaining_usd: float
    fraction_used: float
    warn_fraction: float
    warning: bool

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class BudgetGuard:
    def __init__(self, ledger: Ledger, pricing: Pricing, settings: Settings, events: EventBus) -> None:
        self._ledger = ledger
        self._pricing = pricing
        self._settings = settings
        self._events = events
        self._lock = asyncio.Lock()
        self._reserved = 0.0
        self._warned = False

    @property
    def limit(self) -> float:
        return self._settings.spend_limit_usd

    @property
    def reserved(self) -> float:
        return self._reserved

    def output_tokens_for(self, body: dict[str, Any]) -> int:
        return requested_output_tokens(body) or self._settings.default_max_tokens

    def estimate(self, model: str, body: dict[str, Any]) -> float:
        usage = Usage(
            prompt_tokens=estimate_prompt_tokens(body),
            completion_tokens=self.output_tokens_for(body),
        )
        return self._pricing.cost(model, usage)

    async def acquire(self, amount: float) -> Reservation:
        async with self._lock:
            try:
                spent = self._ledger.total_spent()
            except Exception as e:  # noqa: BLE001 - any DB failure must fail closed
                log.error("budget ledger unavailable: %s", type(e).__name__)
                raise BudgetUnavailable("spend ledger unavailable") from e
            if spent + self._reserved + amount > self.limit:
                raise BudgetExceeded(
                    spent=spent, reserved=self._reserved, estimate=amount, limit=self.limit
                )
            self._reserved += amount
            return Reservation(amount)

    def release(self, r: Reservation) -> None:
        """Synchronous on purpose: safe to call from cancelled tasks / generator cleanup."""
        if not r.released:
            r.released = True
            self._reserved = max(self._reserved - r.amount, 0.0)

    @asynccontextmanager
    async def reserve(self, model: str, body: dict[str, Any]) -> AsyncIterator[Reservation]:
        r = await self.acquire(self.estimate(model, body))
        try:
            yield r
        finally:
            self.release(r)

    def status(self) -> BudgetStatus:
        spent = self._ledger.total_spent()
        limit = self.limit
        fraction = spent / limit if limit > 0 else 1.0
        return BudgetStatus(
            spent_usd=spent,
            reserved_usd=self._reserved,
            limit_usd=limit,
            remaining_usd=max(limit - spent, 0.0),
            fraction_used=fraction,
            warn_fraction=self._settings.budget_warn_fraction,
            warning=fraction >= self._settings.budget_warn_fraction,
        )

    def init_warning_state(self) -> None:
        """Don't re-announce a threshold that was already crossed before this process started."""
        try:
            self._warned = self.status().warning
        except Exception:  # noqa: BLE001
            self._warned = False

    def after_spend(self) -> None:
        if self._warned:
            return
        st = self.status()
        if st.warning:
            self._warned = True
            log.warning("budget warning: %.1f%% of $%.2f used", st.fraction_used * 100, st.limit_usd)
            self._events.publish("budget_warning", st.as_dict())
