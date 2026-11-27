"""Self-grade: Ember judges its own answer (one extra, cheap Ember call).

This module only builds the grader request and parses its verdict; the router
engine makes the call so it goes through the budget guard and the ledger.
Honest limitation: this is the same model grading itself.
"""

from __future__ import annotations

import json
from typing import Any

from app.checks.base import CheckResult, answer_content, answer_message
from app.ledger import message_text

NAME = "self_grade"

SYSTEM_PROMPT = (
    "You are a strict reviewer. Judge whether the ASSISTANT ANSWER fully and correctly satisfies "
    "the USER REQUEST. Fail it if it is wrong, incomplete, ignores instructions or format, or makes "
    'things up. Reply only with JSON: {"pass": boolean, "confidence": number between 0 and 1, '
    '"reason": string under 25 words}.'
)

GRADE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "pass": {"type": "boolean"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "reason": {"type": "string"},
    },
    "required": ["pass", "confidence", "reason"],
    "additionalProperties": False,
}

GRADER_MAX_TOKENS = 2048


def _render_conversation(body: dict[str, Any]) -> str:
    lines = []
    for m in body.get("messages") or []:
        if isinstance(m, dict):
            lines.append(f"[{m.get('role', 'user')}]\n{message_text(m)}")
    return "\n\n".join(lines)


def _render_answer(response: dict[str, Any]) -> str:
    text = answer_content(response)
    calls = answer_message(response).get("tool_calls")
    if calls:
        text += "\n[tool calls]\n" + json.dumps(calls, ensure_ascii=False)
    return text


def build_grader_body(body: dict[str, Any], response: dict[str, Any], reasoning_effort: str) -> dict[str, Any]:
    grader: dict[str, Any] = {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"USER REQUEST (full conversation):\n{_render_conversation(body)}\n\n"
                    f"ASSISTANT ANSWER:\n{_render_answer(response)}"
                ),
            },
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "grade", "schema": GRADE_SCHEMA, "strict": True},
        },
        "temperature": 0,
        "max_tokens": GRADER_MAX_TOKENS,
    }
    if reasoning_effort:
        grader["reasoning_effort"] = reasoning_effort
    return grader


def parse_verdict(grader_response: dict[str, Any], threshold: float, cost_usd: float) -> CheckResult:
    content = answer_content(grader_response).strip()
    try:
        verdict = json.loads(content)
        passed = bool(verdict["pass"])
        confidence = float(verdict["confidence"])
        reason = str(verdict.get("reason", ""))[:300]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return CheckResult(NAME, False, reason="grader reply was not valid verdict JSON", cost_usd=cost_usd)
    ok = passed and confidence >= threshold
    if passed and not ok:
        reason = f"low confidence {confidence:.2f} < {threshold:.2f}: {reason}"
    return CheckResult(NAME, ok, confidence=confidence, reason=reason, cost_usd=cost_usd)
