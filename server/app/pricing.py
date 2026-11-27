"""Loads config/pricing.yaml and turns real API usage into dollars.

Prices are never invented: a model without an entry is a startup error.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class PricingError(RuntimeError):
    pass


@dataclass(frozen=True)
class Rates:
    input_per_mtok: float
    cached_input_per_mtok: float | None
    output_per_mtok: float

    @property
    def cached_rate(self) -> float:
        # No published cached rate -> bill cached tokens at the full input rate (conservative).
        return self.input_per_mtok if self.cached_input_per_mtok is None else self.cached_input_per_mtok


@dataclass(frozen=True)
class ModelPrice:
    model: str
    base: Rates
    long_context: Rates | None = None
    long_context_threshold: int | None = None

    def rates_for(self, prompt_tokens: int) -> Rates:
        """Meta bills the WHOLE request at long-context rates once input exceeds the threshold."""
        if (
            self.long_context is not None
            and self.long_context_threshold is not None
            and prompt_tokens > self.long_context_threshold
        ):
            return self.long_context
        return self.base


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int | None = None

    @classmethod
    def from_openai(cls, usage: dict[str, Any] | None) -> Usage | None:
        if not usage:
            return None
        prompt_details = usage.get("prompt_tokens_details") or {}
        completion_details = usage.get("completion_tokens_details") or {}
        return cls(
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            cached_tokens=int(prompt_details.get("cached_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            reasoning_tokens=(
                int(completion_details["reasoning_tokens"])
                if completion_details.get("reasoning_tokens") is not None
                else None
            ),
        )


def _rates(raw: dict[str, Any], where: str) -> Rates:
    try:
        rates = Rates(
            input_per_mtok=float(raw["input_per_mtok"]),
            cached_input_per_mtok=(
                None if raw.get("cached_input_per_mtok") is None else float(raw["cached_input_per_mtok"])
            ),
            output_per_mtok=float(raw["output_per_mtok"]),
        )
    except (KeyError, TypeError, ValueError) as e:
        raise PricingError(f"{where}: invalid or missing price ({e})") from e
    for v in (rates.input_per_mtok, rates.cached_input_per_mtok, rates.output_per_mtok):
        if v is not None and (v < 0 or math.isnan(v)):
            raise PricingError(f"{where}: prices must be non-negative numbers")
    return rates


@dataclass(frozen=True)
class Pricing:
    checked_at: str
    source: str
    currency: str
    models: dict[str, ModelPrice]

    @classmethod
    def load(cls, path: Path) -> Pricing:
        if not path.exists():
            raise PricingError(f"pricing file not found: {path}")
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for field in ("checked_at", "source", "currency", "models"):
            if not raw.get(field):
                raise PricingError(f"pricing.yaml is missing '{field}'")
        if raw["currency"] != "USD":
            raise PricingError("pricing.yaml currency must be USD")
        models: dict[str, ModelPrice] = {}
        for model_id, entry in raw["models"].items():
            lc = entry.get("long_context")
            models[model_id] = ModelPrice(
                model=model_id,
                base=_rates(entry, model_id),
                long_context=_rates(lc, f"{model_id}.long_context") if lc else None,
                long_context_threshold=int(lc["threshold_input_tokens"]) if lc else None,
            )
        return cls(str(raw["checked_at"]), str(raw["source"]), raw["currency"], models)

    def require(self, model_ids: Iterable[str]) -> None:
        missing = [m for m in model_ids if m not in self.models]
        if missing:
            raise PricingError(
                f"no price configured for {', '.join(missing)} in pricing.yaml. "
                "Add the official per-million-token prices (with source) before starting."
            )

    def get(self, model: str) -> ModelPrice:
        try:
            return self.models[model]
        except KeyError as e:
            raise PricingError(f"no price configured for {model}") from e

    def cost(self, model: str, usage: Usage) -> float:
        rates = self.get(model).rates_for(usage.prompt_tokens)
        uncached = max(usage.prompt_tokens - usage.cached_tokens, 0)
        return (
            uncached * rates.input_per_mtok
            + usage.cached_tokens * rates.cached_rate
            + usage.completion_tokens * rates.output_per_mtok
        ) / 1e6

    def as_dict(self) -> dict[str, Any]:
        def r(x: Rates) -> dict[str, Any]:
            return {
                "input_per_mtok": x.input_per_mtok,
                "cached_input_per_mtok": x.cached_input_per_mtok,
                "output_per_mtok": x.output_per_mtok,
            }

        return {
            "checked_at": self.checked_at,
            "source": self.source,
            "currency": self.currency,
            "models": {
                m: {
                    **r(p.base),
                    "long_context": (
                        {**r(p.long_context), "threshold_input_tokens": p.long_context_threshold}
                        if p.long_context
                        else None
                    ),
                }
                for m, p in self.models.items()
            },
        }


def estimate_prompt_tokens(body: dict[str, Any]) -> int:
    """Spec 6.6: prompt tokens ~= len(json.dumps(messages)) / 4 (tools count too)."""
    payload: dict[str, Any] = {"messages": body.get("messages")}
    if body.get("tools"):
        payload["tools"] = body["tools"]
    if body.get("response_format"):
        payload["response_format"] = body["response_format"]
    return math.ceil(len(json.dumps(payload, ensure_ascii=False)) / 4)


def requested_output_tokens(body: dict[str, Any]) -> int | None:
    value = body.get("max_completion_tokens") or body.get("max_tokens")
    return int(value) if value else None
