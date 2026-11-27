from pathlib import Path

import pytest

from app.main import create_app
from app.pricing import Pricing, PricingError, Usage, estimate_prompt_tokens
from app.settings import REPO_ROOT
from tests.conftest import make_settings

PRICING = Pricing.load(REPO_ROOT / "config" / "pricing.yaml")


def test_real_pricing_file_has_source_and_date():
    assert PRICING.source.startswith("https://")
    assert PRICING.checked_at
    PRICING.require(["muse-ember-1.0", "muse-spark-1.3"])


def test_cost_with_cached_tokens():
    usage = Usage(prompt_tokens=1000, cached_tokens=200, completion_tokens=500)
    expected = (800 * 0.10 + 200 * 0.004 + 500 * 0.50) / 1e6
    assert PRICING.cost("muse-ember-1.0", usage) == pytest.approx(expected)


def test_long_context_bills_whole_request_at_higher_rate():
    usage = Usage(prompt_tokens=200_001, cached_tokens=0, completion_tokens=1000)
    expected = (200_001 * 0.30 + 1000 * 1.50) / 1e6
    assert PRICING.cost("muse-ember-1.0", usage) == pytest.approx(expected)
    # Spark has no long-context premium.
    assert PRICING.cost("muse-spark-1.3", usage) == pytest.approx((200_001 * 1.25 + 1000 * 4.25) / 1e6)


def test_usage_from_openai_reads_cached_and_reasoning_tokens():
    u = Usage.from_openai({
        "prompt_tokens": 10, "completion_tokens": 5,
        "prompt_tokens_details": {"cached_tokens": 4},
        "completion_tokens_details": {"reasoning_tokens": 3},
    })
    assert u == Usage(prompt_tokens=10, cached_tokens=4, completion_tokens=5, reasoning_tokens=3)
    assert Usage.from_openai(None) is None


def test_null_cached_price_falls_back_to_input_price(tmp_path: Path):
    f = tmp_path / "p.yaml"
    f.write_text(
        'checked_at: "2026-11-26"\nsource: "https://example.test"\ncurrency: USD\n'
        "models:\n  m:\n    input_per_mtok: 1.0\n    cached_input_per_mtok: null\n    output_per_mtok: 2.0\n"
    )
    p = Pricing.load(f)
    assert p.cost("m", Usage(prompt_tokens=100, cached_tokens=100, completion_tokens=0)) == pytest.approx(1e-4)


def test_unpriced_model_is_an_error():
    with pytest.raises(PricingError):
        PRICING.require(["muse-ember-1.0", "made-up-model"])


def test_server_refuses_to_start_without_a_price(tmp_path):
    with pytest.raises(PricingError):
        create_app(make_settings(tmp_path, escalation_model="muse-unpriced-9"))


def test_prompt_token_estimate_is_chars_over_four():
    import json
    import math

    body = {"messages": [{"role": "user", "content": "x" * 400}]}
    assert estimate_prompt_tokens(body) == math.ceil(len(json.dumps({"messages": body["messages"]})) / 4)
