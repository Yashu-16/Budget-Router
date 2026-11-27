"""Free JSON check: parse the answer and validate it against response_format's schema."""

from __future__ import annotations

import json
from typing import Any

from jsonschema import exceptions as js_exceptions
from jsonschema import validators

from app.checks.base import CheckResult, answer_content

NAME = "json_schema"


def _path(err: js_exceptions.ValidationError) -> str:
    return "$" + "".join(f"[{p!r}]" if isinstance(p, int) else f".{p}" for p in err.absolute_path)


def validate_instance(instance: Any, schema: dict[str, Any]) -> str | None:
    """Returns None if valid, else a short human-readable error."""
    cls = validators.validator_for(schema)
    try:
        cls.check_schema(schema)
    except js_exceptions.SchemaError as e:
        return f"client schema is invalid: {e.message}"
    validator = cls(schema)
    best = js_exceptions.best_match(validator.iter_errors(instance))
    if best is None:
        return None
    return f"{_path(best)}: {best.message}"[:300]


def check(body: dict[str, Any], response: dict[str, Any], *, forced: bool = False) -> CheckResult | None:
    rf = body.get("response_format") or {}
    kind = rf.get("type") if isinstance(rf, dict) else None
    if kind not in ("json_schema", "json_object") and not forced:
        return None

    content = answer_content(response).strip()
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as e:
        return CheckResult(NAME, False, reason=f"answer is not valid JSON: {e.msg} at char {e.pos}")

    if kind == "json_object" and not isinstance(parsed, dict):
        return CheckResult(NAME, False, reason="response_format json_object requires a JSON object")
    if kind == "json_schema":
        schema = (rf.get("json_schema") or {}).get("schema")
        if isinstance(schema, dict):
            err = validate_instance(parsed, schema)
            if err:
                return CheckResult(NAME, False, reason=f"schema violation at {err}")
    return CheckResult(NAME, True, reason="valid JSON" + (" matching schema" if kind == "json_schema" else ""))
