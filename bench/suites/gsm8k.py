"""GSM8K (openai/gsm8k, config "main", split "test"): first N items in dataset order.

The model must answer as JSON {"reasoning": str, "answer": number} via response_format
json_schema, so the router's JSON check applies. Correct = numeric equality with the
number after '####' in the reference (commas stripped).
"""

from __future__ import annotations

import json
import re
from typing import Any

from bench.suites import Item, answer_text

SCHEMA = {
    "type": "object",
    "properties": {"reasoning": {"type": "string"}, "answer": {"type": "number"}},
    "required": ["reasoning", "answer"],
    "additionalProperties": False,
}
SYSTEM = (
    "Solve the grade-school math word problem. Think it through in 'reasoning', then put only the "
    "final numeric answer in 'answer' (a number, no units)."
)
MAX_TOKENS = 4096


def reference_number(answer: str) -> float:
    tail = answer.split("####")[-1].strip().replace(",", "").replace("$", "")
    return float(tail)


class GSM8K:
    name = "gsm8k"
    dataset = "openai/gsm8k"

    def load(self, n: int) -> list[Item]:
        from datasets import load_dataset

        ds = load_dataset(self.dataset, "main", split="test")
        items = []
        for i, row in enumerate(ds.select(range(min(n, len(ds))))):
            items.append(Item(
                item_id=str(i),
                body={
                    "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": row["question"]}],
                    "response_format": {"type": "json_schema",
                                        "json_schema": {"name": "solution", "schema": SCHEMA, "strict": True}},
                    "max_tokens": MAX_TOKENS,
                },
                reference=reference_number(row["answer"]),
            ))
        return items

    def grade(self, item: Item, response: dict[str, Any]) -> tuple[bool, str]:
        text = answer_text(response)
        try:
            value = json.loads(text)["answer"]
            if isinstance(value, str):
                value = float(re.sub(r"[,$\s]", "", value))
            got = float(value)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return False, f"unparseable answer: {text[:120]!r}"
        ok = abs(got - float(item.reference)) < 1e-6
        return ok, f"got {got:g}, expected {float(item.reference):g}"
