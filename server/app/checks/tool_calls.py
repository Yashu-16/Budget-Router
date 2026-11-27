"""Free tool-call check: each call must name a declared tool with schema-valid JSON arguments."""

from __future__ import annotations

import json
from typing import Any

from app.checks.base import CheckResult, answer_message
from app.checks.json_schema import validate_instance

NAME = "tool_calls"


def check(body: dict[str, Any], response: dict[str, Any]) -> CheckResult | None:
    tools = body.get("tools") or []
    calls = answer_message(response).get("tool_calls") or []
    if not tools or not calls:
        return None

    declared: dict[str, dict[str, Any] | None] = {}
    for t in tools:
        fn = (t or {}).get("function") or {}
        if fn.get("name"):
            declared[fn["name"]] = fn.get("parameters")

    for call in calls:
        fn = (call or {}).get("function") or {}
        name = fn.get("name")
        if name not in declared:
            return CheckResult(NAME, False, reason=f"called undeclared tool {name!r}")
        raw = fn.get("arguments") or "{}"
        try:
            args = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError as e:
            return CheckResult(NAME, False, reason=f"{name}: arguments are not valid JSON ({e.msg})")
        schema = declared[name]
        if isinstance(schema, dict):
            err = validate_instance(args, schema)
            if err:
                return CheckResult(NAME, False, reason=f"{name}: argument schema violation at {err}")
    return CheckResult(NAME, True, reason=f"{len(calls)} tool call(s) valid")
