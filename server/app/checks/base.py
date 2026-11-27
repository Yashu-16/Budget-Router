from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class CheckResult:
    name: str
    passed: bool
    confidence: float | None = None
    reason: str = ""
    cost_usd: float = 0.0

    @property
    def header(self) -> str:
        return f"{self.name}:{'pass' if self.passed else 'fail'}"


def first_choice(response: dict[str, Any]) -> dict[str, Any]:
    choices = response.get("choices") or []
    return choices[0] if choices else {}


def answer_message(response: dict[str, Any]) -> dict[str, Any]:
    return first_choice(response).get("message") or {}


def answer_content(response: dict[str, Any]) -> str:
    content = answer_message(response).get("content")
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""
