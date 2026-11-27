"""HumanEval (openai/openai_humaneval, split "test"): first N problems in dataset order.

The model returns the completed function in one fenced python block, so the router's
python (ast.parse) check applies. Grading EXECUTES model-generated code, so it runs in
bench/sandbox.py on the developer's machine (Docker, no network, by default), never
on the deployed router.
"""

from __future__ import annotations

import re
from typing import Any

from bench.sandbox import run_program
from bench.suites import Item, answer_text

FENCE = re.compile(r"```[ \t]*(?:python3?|py)?[^\n]*\n(.*?)```", re.DOTALL | re.IGNORECASE)
INSTRUCTION = (
    "Complete the following Python function. Return the complete function (signature, any imports "
    "it needs, and body) in a single ```python code block and nothing else.\n\n"
)
MAX_TOKENS = 4096


def extract_code(text: str) -> str | None:
    blocks = FENCE.findall(text)
    return max(blocks, key=len) if blocks else None


def header_imports(prompt: str) -> str:
    return "\n".join(line for line in prompt.splitlines() if line.startswith(("import ", "from ")))


class HumanEval:
    name = "humaneval"
    dataset = "openai/openai_humaneval"

    def __init__(self, sandbox: str = "docker") -> None:
        self.sandbox = sandbox

    def load(self, n: int) -> list[Item]:
        from datasets import load_dataset

        ds = load_dataset(self.dataset, split="test")
        items = []
        for row in ds.select(range(min(n, len(ds)))):
            items.append(Item(
                item_id=row["task_id"],
                body={"messages": [{"role": "user", "content": INSTRUCTION + row["prompt"]}], "max_tokens": MAX_TOKENS},
                reference={"prompt": row["prompt"], "test": row["test"], "entry_point": row["entry_point"]},
            ))
        return items

    def grade(self, item: Item, response: dict[str, Any]) -> tuple[bool, str]:
        code = extract_code(answer_text(response))
        if code is None:
            return False, "no fenced code block"
        ref = item.reference
        program = "\n\n".join([header_imports(ref["prompt"]), code, ref["test"], f"check({ref['entry_point']})", ""])
        ok, detail = run_program(program, mode=self.sandbox)
        return ok, detail
