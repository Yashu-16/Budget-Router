"""Offline tests for grading and reporting (no datasets, no API)."""

import json

from bench.report import comparison_rows, markdown
from bench.sandbox import run_program
from bench.suites import Item
from bench.suites.gsm8k import GSM8K, reference_number
from bench.suites.humaneval import extract_code, header_imports


def resp(text: str) -> dict:
    return {"choices": [{"message": {"content": text}}]}


def test_gsm8k_reference_and_grading():
    assert reference_number("blah\n#### 1,234") == 1234
    item = Item("0", {}, 72.0)
    assert GSM8K().grade(item, resp(json.dumps({"reasoning": "x", "answer": 72})))[0]
    assert not GSM8K().grade(item, resp(json.dumps({"reasoning": "x", "answer": 71})))[0]
    assert not GSM8K().grade(item, resp("seventy-two"))[0]


def test_humaneval_extraction():
    assert extract_code("```python\ndef f():\n    return 1\n```") == "def f():\n    return 1\n"
    assert extract_code("no code") is None
    assert header_imports("from typing import List\n\n\ndef f(): ...") == "from typing import List"


def test_local_sandbox_pass_fail_timeout():
    assert run_program("assert 1 + 1 == 2", mode="local")[0]
    ok, detail = run_program("assert 1 == 2, 'nope'", mode="local")
    assert not ok and "nope" in detail
    assert run_program("while True: pass", mode="local") == (False, "timeout")


def test_report_quality_and_cost_vs_baseline():
    def run(mode, acc, cost):
        return {"suite": "gsm8k", "mode": mode, "status": "complete", "n_items": 10, "accuracy": acc,
                "total_cost_usd": cost, "cost_per_correct": cost / (acc * 10), "escalation_rate": 0.2,
                "p50_latency_ms": 1500, "started_at": "2026-12-01T00:00:00Z", "finished_at": "2026-12-01T01:00:00Z",
                "notes": None}
    runs = [run("escalate_only", 0.9, 0.10), run("auto", 0.85, 0.03), run("ember_only", 0.8, 0.01)]
    rows = {r["mode"]: r for r in comparison_rows(runs)}
    assert abs(rows["auto"]["quality_retained"] - 0.85 / 0.9) < 1e-9
    assert abs(rows["auto"]["cost_saved"] - 0.7) < 1e-9
    md = markdown(runs)
    assert "| gsm8k | auto | 10 | 85.0% |" in md
    assert markdown([]) == "_No finished benchmark runs yet._"
