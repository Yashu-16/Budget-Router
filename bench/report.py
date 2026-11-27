"""Comparison table across modes, from real runs stored by the router."""

from __future__ import annotations

from typing import Any

MODES = ("ember_only", "escalate_only", "auto")


def usd(v: float | None) -> str:
    if v is None:
        return "—"
    return f"${v:.6f}" if abs(v) < 0.01 else f"${v:,.4f}"


def pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def latest_runs(runs: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for r in runs:
        if r["status"] == "running":
            continue
        key = (r["suite"], r["mode"])
        if key not in latest or r["started_at"] > latest[key]["started_at"]:
            latest[key] = r
    return latest


def comparison_rows(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    latest = latest_runs(runs)
    rows = []
    for suite in sorted({s for s, _ in latest}):
        base = latest.get((suite, "escalate_only"))
        for mode in MODES:
            run = latest.get((suite, mode))
            if not run:
                continue
            quality = (run["accuracy"] / base["accuracy"]) if base and base["accuracy"] and run["accuracy"] is not None else None
            saved = (1 - run["total_cost_usd"] / base["total_cost_usd"]) if (
                base and base["total_cost_usd"] and run["total_cost_usd"] is not None
                and run["n_items"] == base["n_items"]) else None
            rows.append({"suite": suite, "mode": mode, "run": run, "quality_retained": quality, "cost_saved": saved})
    return rows


def markdown(runs: list[dict[str, Any]]) -> str:
    rows = comparison_rows(runs)
    if not rows:
        return "_No finished benchmark runs yet._"
    out = [
        "| Suite | Mode | N | Accuracy | Total cost | Cost / correct | Escalation rate | p50 latency "
        "| Quality retained vs escalate_only | Cost saved vs escalate_only |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        run = r["run"]
        p50 = run["p50_latency_ms"]
        out.append(
            f"| {r['suite']} | {r['mode']} | {run['n_items']} | {pct(run['accuracy'])} | {usd(run['total_cost_usd'])} "
            f"| {usd(run['cost_per_correct'])} | {pct(run['escalation_rate']) if r['mode'] == 'auto' else '—'} "
            f"| {'—' if p50 is None else f'{p50 / 1000:.2f} s'} | {pct(r['quality_retained'])} | {pct(r['cost_saved'])} |"
        )
    dates = sorted((r["run"]["finished_at"] or r["run"]["started_at"])[:10] for r in rows)
    notes = [f"- {r['suite']}/{r['mode']}: {r['run']['notes']}" for r in rows if r["run"].get("notes")]
    out.append("")
    out.append(f"_Run {dates[0]}{'' if dates[0] == dates[-1] else ' to ' + dates[-1]} through the live router: "
               "real calls, real token usage, Meta list prices. Metrics computed server-side from the ledger._")
    if notes:
        out += ["", *notes]
    return "\n".join(out)
