"""Free Python check: ast.parse every fenced python block. Code is NEVER executed here."""

from __future__ import annotations

import ast
import re
import warnings
from typing import Any

from app.checks.base import CheckResult, answer_content
from app.ledger import message_text

NAME = "python"

_FENCE = re.compile(r"```[ \t]*(?:python3?|py)\b[^\n]*\n(.*?)```", re.IGNORECASE | re.DOTALL)
_ASKS_FOR_PYTHON = re.compile(r"\bpython\b|\.py\b", re.IGNORECASE)


def python_blocks(text: str) -> list[str]:
    return [m.group(1) for m in _FENCE.finditer(text)]


def _last_user_text(body: dict[str, Any]) -> str:
    for msg in reversed(body.get("messages") or []):
        if isinstance(msg, dict) and msg.get("role") == "user":
            return message_text(msg)
    return ""


def check(body: dict[str, Any], response: dict[str, Any], *, forced: bool = False) -> CheckResult | None:
    blocks = python_blocks(answer_content(response))
    if not forced and not (blocks and _ASKS_FOR_PYTHON.search(_last_user_text(body))):
        return None
    if not blocks:
        return CheckResult(NAME, False, reason="no fenced ```python block in the answer")
    for i, code in enumerate(blocks, 1):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                ast.parse(code)
        except SyntaxError as e:
            return CheckResult(NAME, False, reason=f"SyntaxError: {e.msg} (block {i}, line {e.lineno})")
    return CheckResult(NAME, True, reason=f"{len(blocks)} python block(s) parse")
