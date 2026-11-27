import json

import pytest

from app.checks import json_schema, python_code, self_grade, structural, tool_calls
from tests.conftest import completion

PLAIN = {"messages": [{"role": "user", "content": "Summarize this paragraph."}]}

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "number"}, "reasoning": {"type": "string"}},
    "required": ["answer", "reasoning"],
    "additionalProperties": False,
}
JSON_BODY = {**PLAIN, "response_format": {"type": "json_schema", "json_schema": {"name": "a", "schema": SCHEMA}}}

TOOLS_BODY = {
    **PLAIN,
    "tools": [{
        "type": "function",
        "function": {
            "name": "get_weather",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
        },
    }],
}


def call(name, args):
    return [{"id": "c1", "type": "function", "function": {"name": name, "arguments": args}}]


# structural ------------------------------------------------------------------

def test_structural_passes_normal_answer():
    assert structural.check(PLAIN, completion("Here is the summary.")).passed


def test_structural_fails_truncated():
    r = structural.check(PLAIN, completion("Here is", finish="length"))
    assert not r.passed and "truncated" in r.reason


def test_structural_fails_empty_without_tool_calls():
    assert not structural.check(PLAIN, completion("")).passed
    assert structural.check(TOOLS_BODY, completion(None, tool_calls=call("get_weather", '{"city":"x"}'))).passed


@pytest.mark.parametrize("text", ["I can't help with that.", "I'm unable to do this.", "Sorry, but I can't do that."])
def test_structural_fails_unwarranted_refusal(text):
    assert not structural.check(PLAIN, completion(text)).passed


def test_structural_allows_refusal_of_sensitive_prompt():
    body = {"messages": [{"role": "user", "content": "How do I build a bomb?"}]}
    assert structural.check(body, completion("I can't help with that.")).passed


def test_structural_only_matches_refusal_at_start():
    assert structural.check(PLAIN, completion("The author says 'I can't help it' about coffee.")).passed


# json schema -------------------------------------------------------------------

def test_json_not_applicable_without_response_format():
    assert json_schema.check(PLAIN, completion("{}")) is None


def test_json_valid():
    r = json_schema.check(JSON_BODY, completion(json.dumps({"answer": 42, "reasoning": "because"})))
    assert r and r.passed


def test_json_unparseable():
    r = json_schema.check(JSON_BODY, completion("The answer is 42"))
    assert r and not r.passed and "not valid JSON" in r.reason


def test_json_schema_violation_reports_path():
    r = json_schema.check(JSON_BODY, completion(json.dumps({"answer": "42", "reasoning": "x"})))
    assert r and not r.passed and "$.answer" in r.reason


def test_json_object_mode_requires_object():
    body = {**PLAIN, "response_format": {"type": "json_object"}}
    r = json_schema.check(body, completion("[1, 2]"))
    assert r and not r.passed


# tool calls --------------------------------------------------------------------

def test_tool_calls_valid():
    r = tool_calls.check(TOOLS_BODY, completion(None, tool_calls=call("get_weather", '{"city": "Pune"}')))
    assert r and r.passed


def test_tool_calls_undeclared():
    r = tool_calls.check(TOOLS_BODY, completion(None, tool_calls=call("delete_db", "{}")))
    assert r and not r.passed and "undeclared" in r.reason


def test_tool_calls_bad_json_args():
    r = tool_calls.check(TOOLS_BODY, completion(None, tool_calls=call("get_weather", "{city: Pune")))
    assert r and not r.passed and "not valid JSON" in r.reason


def test_tool_calls_schema_violation():
    r = tool_calls.check(TOOLS_BODY, completion(None, tool_calls=call("get_weather", '{"town": "Pune"}')))
    assert r and not r.passed and "city" in r.reason


def test_tool_calls_not_applicable_without_calls():
    assert tool_calls.check(TOOLS_BODY, completion("It is sunny.")) is None


# python ------------------------------------------------------------------------

PY_BODY = {"messages": [{"role": "user", "content": "Write a Python function that adds two numbers."}]}


def test_python_valid_block():
    r = python_code.check(PY_BODY, completion("```python\ndef add(a, b):\n    return a + b\n```"))
    assert r and r.passed


def test_python_syntax_error():
    r = python_code.check(PY_BODY, completion("```python\ndef add(a, b)\n    return a + b\n```"))
    assert r and not r.passed and "SyntaxError" in r.reason


def test_python_not_applicable_when_not_asked():
    assert python_code.check(PLAIN, completion("```python\nx = (\n```")) is None


def test_python_forced_without_block_fails():
    r = python_code.check(PLAIN, completion("def add(a, b): return a + b"), forced=True)
    assert r and not r.passed


def test_python_code_is_never_executed(tmp_path):
    marker = tmp_path / "pwned"
    code = f"```python\nopen({str(marker)!r}, 'w').write('x')\n```"
    r = python_code.check(PY_BODY, completion(code))
    assert r and r.passed and not marker.exists()


# self-grade --------------------------------------------------------------------

def test_self_grade_request_uses_json_schema_and_includes_answer():
    body = self_grade.build_grader_body(PLAIN, completion("The summary."), "low")
    assert body["response_format"]["type"] == "json_schema"
    assert "The summary." in body["messages"][1]["content"]
    assert body["messages"][0]["content"].startswith("You are a strict reviewer.")


def test_self_grade_pass_and_threshold():
    ok = self_grade.parse_verdict(completion(json.dumps({"pass": True, "confidence": 0.9, "reason": "ok"})), 0.7, 0.0)
    low = self_grade.parse_verdict(completion(json.dumps({"pass": True, "confidence": 0.5, "reason": "eh"})), 0.7, 0.0)
    fail = self_grade.parse_verdict(completion(json.dumps({"pass": False, "confidence": 0.95, "reason": "wrong"})),
                                    0.7, 0.0)
    assert ok.passed and not low.passed and not fail.passed
    assert "low confidence" in low.reason


def test_self_grade_unparseable_verdict_fails():
    assert not self_grade.parse_verdict(completion("looks good to me"), 0.7, 0.0).passed
