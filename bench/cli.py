"""Real benchmarks through a running Budget Router.

    python -m bench.cli estimate --suite gsm8k --n 100 --modes ember_only,escalate_only,auto
    python -m bench.cli run      --suite gsm8k --n 100 --modes ember_only,escalate_only,auto --max-spend 2.50
    python -m bench.cli report   --format markdown

Every item is a real, billed call (X-Router-Source: benchmark, cache off), recorded in the
router's ledger and counted against its budget. `run` reserves each item's worst-case
cost before sending it and stops cleanly when --max-spend would be exceeded; partial
runs are recorded as `aborted` with their real numbers.
"""

from __future__ import annotations

import asyncio
import json
import math
import subprocess  # noqa: S404
import time
from pathlib import Path
from typing import Any

import typer

from bench.client import ROOT, Router
from bench.report import markdown, usd
from bench.suites import Item, Suite, get_suite

app = typer.Typer(add_completion=False, no_args_is_help=True)
MODES = ("ember_only", "escalate_only", "auto")


def parse_modes(raw: str) -> list[str]:
    modes = [m.strip() for m in raw.split(",") if m.strip()]
    bad = [m for m in modes if m not in MODES]
    if bad:
        raise typer.BadParameter(f"unknown modes {bad}; choose from {MODES}")
    return modes


def git_sha() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,  # noqa: S603,S607
                              cwd=ROOT, timeout=10).stdout.strip() or None
    except OSError:
        return None


def dataset_revision(dataset: str) -> str | None:
    try:
        from huggingface_hub import HfApi

        return HfApi().dataset_info(dataset).sha
    except Exception:  # noqa: BLE001 - revision is informational
        return None


def prompt_tokens(body: dict[str, Any]) -> int:
    payload: dict[str, Any] = {"messages": body["messages"]}
    if body.get("response_format"):
        payload["response_format"] = body["response_format"]
    return math.ceil(len(json.dumps(payload, ensure_ascii=False)) / 4)


def call_cost(rates: dict[str, Any], prompt: int, completion: int) -> float:
    lc = rates.get("long_context")
    r = lc if lc and prompt > lc["threshold_input_tokens"] else rates
    return (prompt * r["input_per_mtok"] + completion * r["output_per_mtok"]) / 1e6


def worst_case(item: Item, mode: str, cfg: dict[str, Any]) -> float:
    """Upper bound for one item: every call uses its full max_tokens, auto always escalates."""
    prices = cfg["pricing"]["models"]
    p, out = prompt_tokens(item.body), int(item.body.get("max_tokens") or cfg["default_max_tokens"])
    ember, big = prices[cfg["ember_model"]], prices[cfg["escalation_model"]]
    if mode == "ember_only":
        return call_cost(ember, p, out)
    if mode == "escalate_only":
        return call_cost(big, p, out)
    return call_cost(ember, p, out) + call_cost(big, p, out)


@app.command()
def estimate(
    suite: str = typer.Option(..., help="gsm8k or humaneval"),
    n: int = typer.Option(100, min=1),
    modes: str = typer.Option(",".join(MODES)),
    router_url: str = typer.Option("http://localhost:8080", "--router"),
) -> None:
    """Projected cost from the router's real prices. Spends nothing."""
    asyncio.run(_estimate(get_suite(suite), n, parse_modes(modes), router_url))


async def _estimate(s: Suite, n: int, modes: list[str], url: str) -> None:
    router = Router(url)
    try:
        cfg = await router.admin_get("/config")
        stats = await router.admin_get("/stats")
        runs = (await router.admin_get("/benchmarks"))["items"]
    finally:
        await router.aclose()
    items = s.load(n)
    print(f"{s.name}: {len(items)} items, prices checked {cfg['pricing']['checked_at']} ({cfg['pricing']['source']})")
    total = 0.0
    for mode in modes:
        bound = sum(worst_case(i, mode, cfg) for i in items)
        total += bound
        observed = [r for r in runs if r["suite"] == s.name and r["mode"] == mode and r["total_cost_usd"]]
        obs = ""
        if observed:
            per_item = sum(r["total_cost_usd"] for r in observed) / sum(r["n_items"] for r in observed)
            obs = f" | observed so far: {usd(per_item)}/item -> {usd(per_item * len(items))}"
        print(f"  {mode:<14} worst case {usd(bound)}{obs}")
    b = stats["budget"]
    print(f"worst case total {usd(total)}; budget remaining {usd(b['remaining_usd'])} of {usd(b['limit_usd'])}")


class Spend:
    def __init__(self, limit: float) -> None:
        self.limit, self.actual, self.reserved = limit, 0.0, 0.0
        self.lock = asyncio.Lock()
        self.stopped = False

    async def reserve(self, amount: float) -> bool:
        async with self.lock:
            if self.stopped or self.actual + self.reserved + amount > self.limit:
                self.stopped = True
                return False
            self.reserved += amount
            return True

    def settle(self, reserved: float, actual: float) -> None:
        self.reserved -= reserved
        self.actual += actual


@app.command()
def run(
    suite: str = typer.Option(..., help="gsm8k or humaneval"),
    n: int = typer.Option(100, min=1),
    modes: str = typer.Option(",".join(MODES)),
    max_spend: float = typer.Option(..., help="hard cap in USD for this whole command"),
    concurrency: int = typer.Option(4, min=1, max=16),
    sandbox: str = typer.Option("docker", help="humaneval grading sandbox: docker or local"),
    router_url: str = typer.Option("http://localhost:8080", "--router"),
) -> None:
    """Run the suite for real across modes (billed)."""
    kwargs = {"sandbox": sandbox} if suite == "humaneval" else {}
    if suite == "humaneval" and sandbox == "docker":
        from bench.sandbox import docker_available

        if not docker_available():
            raise typer.BadParameter("Docker isn't running; start it or pass --sandbox local (no network isolation).")
    asyncio.run(_run(get_suite(suite, **kwargs), n, parse_modes(modes), max_spend, concurrency, router_url))


async def _run(s: Suite, n: int, modes: list[str], max_spend: float, concurrency: int, url: str) -> None:
    items = s.load(n)
    router = Router(url)
    spend = Spend(max_spend)
    revision, sha = dataset_revision(s.dataset), git_sha()
    try:
        cfg = await router.admin_get("/config")
        for mode in modes:
            if spend.stopped:
                print(f"skipping {mode}: --max-spend reached")
                continue
            await _run_mode(router, s, items, mode, cfg, spend, concurrency, revision, sha)
        print(f"\nspent {usd(spend.actual)} of --max-spend {usd(max_spend)}")
        print(markdown((await router.admin_get("/benchmarks"))["items"]))
    finally:
        await router.aclose()


async def _run_mode(router: Router, s: Suite, items: list[Item], mode: str, cfg: dict[str, Any], spend: Spend,
                    concurrency: int, revision: str | None, sha: str | None) -> None:
    run = await router.admin_post("/benchmarks", {"suite": s.name, "mode": mode, "n_items": len(items),
                                                  "dataset_revision": revision, "git_sha": sha})
    print(f"\n[{s.name}/{mode}] run #{run['id']}: {len(items)} items")
    sem = asyncio.Semaphore(concurrency)
    results: list[dict[str, Any]] = []
    abort_reason: str | None = None
    t0 = time.perf_counter()

    async def one(item: Item) -> None:
        nonlocal abort_reason
        async with sem:
            bound = worst_case(item, mode, cfg)
            if abort_reason or not await spend.reserve(bound):
                abort_reason = abort_reason or "--max-spend would be exceeded"
                return
            actual = 0.0
            try:
                r = await router.chat(item.body, mode)
                actual = float(r.headers.get("x-router-cost-usd") or 0.0)
                rid = r.headers.get("x-router-request-id")
                if r.status_code == 402:
                    abort_reason = "router budget exhausted (402)"
                    return
                if r.status_code != 200:
                    results.append({"item_id": item.item_id, "request_id": rid, "correct": False,
                                    "detail": f"HTTP {r.status_code}: {r.text[:200]}"})
                    return
                ok, detail = await asyncio.to_thread(s.grade, item, r.json())
                results.append({"item_id": item.item_id, "request_id": rid, "correct": ok,
                                "detail": f"[{r.headers.get('x-router-route')}] {detail}"})
            finally:
                spend.settle(bound, actual)
            done = len(results)
            if done % 10 == 0:
                acc = sum(1 for x in results if x["correct"]) / done
                print(f"  {done}/{len(items)}  acc {acc:.1%}  spent {usd(spend.actual)}")

    await asyncio.gather(*(one(i) for i in items))
    for start in range(0, len(results), 200):
        await router.admin_post(f"/benchmarks/{run['id']}/items", results[start:start + 200])
    status = "aborted" if abort_reason else "complete"
    final = await router.admin_post(f"/benchmarks/{run['id']}/finish", {"status": status, "notes": abort_reason})
    print(f"  {status}: accuracy {final['accuracy']}, cost {usd(final['total_cost_usd'])}, "
          f"{time.perf_counter() - t0:.0f}s" + (f" ({abort_reason})" if abort_reason else ""))


@app.command()
def report(
    format: str = typer.Option("markdown", help="markdown"),
    router_url: str = typer.Option("http://localhost:8080", "--router"),
    out: Path = typer.Option(ROOT / "bench" / "results" / "report.md"),
) -> None:
    """Print the comparison table from the router's stored runs."""
    async def go() -> list[dict[str, Any]]:
        router = Router(router_url)
        try:
            return list((await router.admin_get("/benchmarks"))["items"])
        finally:
            await router.aclose()

    text = markdown(asyncio.run(go()))
    print(text)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    app()
