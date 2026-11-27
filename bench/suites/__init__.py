from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class Item:
    item_id: str
    body: dict[str, Any]  # OpenAI chat body sent through the router
    reference: Any  # whatever the grader needs


class Suite(Protocol):
    name: str
    dataset: str

    def load(self, n: int) -> list[Item]: ...
    def grade(self, item: Item, response: dict[str, Any]) -> tuple[bool, str]: ...


def get_suite(name: str, **kwargs: Any) -> Suite:
    if name == "gsm8k":
        from bench.suites.gsm8k import GSM8K

        return GSM8K()
    if name == "humaneval":
        from bench.suites.humaneval import HumanEval

        return HumanEval(**kwargs)
    raise ValueError(f"unknown suite {name!r} (gsm8k, humaneval)")


def answer_text(response: dict[str, Any]) -> str:
    choices = response.get("choices") or [{}]
    return (choices[0].get("message") or {}).get("content") or ""
