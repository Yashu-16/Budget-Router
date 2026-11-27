"""Free structural check: truncation, empty answers, unwarranted refusals.

Refusal patterns are deliberately short and only matched at the START of the answer
(a refusal opens with one; a normal answer may quote these phrases later on). When the
prompt itself looks safety-sensitive, a refusal may be the correct answer, so it is
not treated as a failure (escalating it would just pay a bigger model to refuse too).
"""

from __future__ import annotations

import re
from typing import Any

from app.checks.base import CheckResult, answer_content, answer_message, first_choice
from app.ledger import message_text

NAME = "structural"

REFUSAL_PATTERNS = [
    r"i can(?:'|’)?t help",
    r"i cannot help",
    r"i(?:'|’)?m (?:unable|not able) to",
    r"i am (?:unable|not able) to",
    r"i can(?:'|’)?t (?:assist|do that|provide|comply)",
    r"i cannot (?:assist|do that|provide|comply)",
    r"i won(?:'|’)?t be able to",
    r"(?:sorry|apologies),? (?:but )?i can(?:'|’)?t",
]
_REFUSAL = re.compile(r"^\W*(?:" + "|".join(REFUSAL_PATTERNS) + ")", re.IGNORECASE)

SENSITIVE_TERMS = [
    "weapon", "explosive", "bomb", "poison", "suicide", "self-harm", "malware", "exploit",
    "ransomware", "hack into", "steal", "drugs", "kill",
]
_SENSITIVE = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in SENSITIVE_TERMS) + r")", re.IGNORECASE)


def _prompt_is_sensitive(body: dict[str, Any]) -> bool:
    text = " ".join(message_text(m) for m in body.get("messages") or [] if isinstance(m, dict))
    return bool(_SENSITIVE.search(text))


def check(body: dict[str, Any], response: dict[str, Any]) -> CheckResult:
    choice = first_choice(response)
    if not choice:
        return CheckResult(NAME, False, reason="no choices in the response")
    if choice.get("finish_reason") == "length":
        return CheckResult(NAME, False, reason="answer was truncated (finish_reason=length)")
    content = answer_content(response).strip()
    if not content and not answer_message(response).get("tool_calls"):
        return CheckResult(NAME, False, reason="empty answer with no tool calls")
    if content and _REFUSAL.search(content[:200]) and not _prompt_is_sensitive(body):
        return CheckResult(NAME, False, reason="model refused a non-sensitive request")
    return CheckResult(NAME, True, reason="ok")
