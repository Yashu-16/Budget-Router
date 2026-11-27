"""M0: verify the upstream Meta Model API before building on it.

1. GET {META_BASE_URL}/models  -> print the real model IDs.
2. Check every configured model has a price in config/pricing.yaml.
3. Make ONE tiny real Ember completion, print the answer, usage and cost.

Every call it makes is appended to data/precursor_calls.jsonl so the M1
ledger can import it and the $10 budget accounting stays complete.
The key is read from .env and is never printed.

Run:  uv run --python 3.12 --with httpx --with pyyaml scripts/verify_upstream.py
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "precursor_calls.jsonl"
MAX_SCRIPT_SPEND_USD = 0.05  # hard cap for everything this script ever spends


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    path = ROOT / ".env"
    if not path.exists():
        sys.exit("No .env file. Copy .env.example to .env and set META_API_KEY.")
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #", 1)[0].strip().strip('"').strip("'")
        env[k.strip()] = v
    return env


def logged_spend() -> float:
    if not LOG.exists():
        return 0.0
    return sum(json.loads(l)["cost_usd"] for l in LOG.read_text().splitlines() if l.strip())


def cost(price: dict, usage: dict) -> float:
    prompt = usage.get("prompt_tokens", 0)
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    out = usage.get("completion_tokens", 0)
    tier = price
    lc = price.get("long_context")
    if lc and prompt > lc["threshold_input_tokens"]:
        tier = lc
    cached_price = tier.get("cached_input_per_mtok")
    if cached_price is None:
        cached_price = tier["input_per_mtok"]
    return ((prompt - cached) * tier["input_per_mtok"] + cached * cached_price
            + out * tier["output_per_mtok"]) / 1e6


def main() -> None:
    env = load_env()
    key = env.get("META_API_KEY")
    if not key:
        sys.exit("META_API_KEY is empty in .env")
    base = env.get("META_BASE_URL", "https://api.meta.ai/v1").rstrip("/")
    ember = env.get("EMBER_MODEL", "muse-ember-1.0")
    escalation = env.get("ESCALATION_MODEL") or ""
    pricing = yaml.safe_load((ROOT / "config" / "pricing.yaml").read_text())
    headers = {"Authorization": f"Bearer {key}"}

    with httpx.Client(timeout=60) as c:
        r = c.get(f"{base}/models", headers=headers)
        print(f"GET /models -> {r.status_code}")
        r.raise_for_status()
        ids = [m["id"] for m in r.json().get("data", [])]
        print("Models returned by the API:")
        for i in ids:
            print(f"  - {i}{'  (priced)' if i in pricing['models'] else ''}")

        problems = []
        for m in filter(None, [ember, escalation]):
            if m not in ids:
                problems.append(f"{m} is configured but NOT returned by /models")
            if m not in pricing["models"]:
                problems.append(f"{m} has no entry in config/pricing.yaml")
        for p in problems:
            print("PROBLEM:", p)

        if logged_spend() >= MAX_SCRIPT_SPEND_USD:
            sys.exit(f"Refusing: precursor spend already >= ${MAX_SCRIPT_SPEND_USD}")

        body = {
            "model": ember,
            "messages": [{"role": "user", "content": "In one short sentence, what is a reverse proxy?"}],
            "max_tokens": 400,
            "temperature": 0,
        }
        t0 = time.perf_counter()
        r = c.post(f"{base}/chat/completions", headers=headers, json=body)
        latency = int((time.perf_counter() - t0) * 1000)
        print(f"\nPOST /chat/completions ({ember}) -> {r.status_code} in {latency} ms")
        if r.status_code != 200:
            print(r.text[:1000])
            sys.exit(1)
        data = r.json()
        usage = data.get("usage", {})
        usd = cost(pricing["models"][ember], usage)
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps({
                "created_at": datetime.now(timezone.utc).isoformat(),
                "purpose": "M0 verify", "model": ember,
                "usage": usage, "cost_usd": usd, "latency_ms": latency,
            }) + "\n")
        choice = data["choices"][0]
        print("finish_reason:", choice.get("finish_reason"))
        print("answer:", (choice["message"].get("content") or "").strip())
        print("usage:", json.dumps(usage))
        print(f"cost: ${usd:.6f}   (precursor total: ${logged_spend():.6f})")
        print("response keys:", sorted(data.keys()))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
