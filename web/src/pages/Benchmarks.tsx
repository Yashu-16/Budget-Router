import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { Card, EmptyState, ErrorNote, Spinner } from "../components/ui";
import { api, type BenchmarkRun } from "../lib/api";
import { int, ms, pct, usd, when } from "../lib/format";
import { chartColors, type Theme } from "../lib/theme";

const MODES = ["ember_only", "escalate_only", "auto"] as const;
type Mode = (typeof MODES)[number];

interface Row {
  suite: string;
  mode: Mode;
  run: BenchmarkRun;
  qualityRetained: number | null;
  costSaved: number | null;
}

/** Latest finished run per (suite, mode), plus % quality retained / % cost saved vs. escalate_only. */
export function comparison(runs: BenchmarkRun[]): Row[] {
  const latest = new Map<string, BenchmarkRun>();
  for (const r of runs) {
    if (r.status === "running") continue;
    const key = `${r.suite}|${r.mode}`;
    const prev = latest.get(key);
    if (!prev || r.started_at > prev.started_at) latest.set(key, r);
  }
  const rows: Row[] = [];
  const suites = [...new Set([...latest.values()].map((r) => r.suite))].sort();
  for (const suite of suites) {
    const base = latest.get(`${suite}|escalate_only`);
    for (const mode of MODES) {
      const run = latest.get(`${suite}|${mode}`);
      if (!run) continue;
      rows.push({
        suite, mode, run,
        qualityRetained: base?.accuracy && run.accuracy !== null ? run.accuracy / base.accuracy : null,
        costSaved: base?.total_cost_usd && run.total_cost_usd !== null && run.n_items === base.n_items
          ? 1 - run.total_cost_usd / base.total_cost_usd : null,
      });
    }
  }
  return rows;
}

export function toMarkdown(rows: Row[]): string {
  const head = "| Suite | Mode | N | Accuracy | Total cost | Cost / correct | Escalation rate | p50 latency | Quality retained vs escalate_only | Cost saved vs escalate_only |";
  const sep = "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|";
  const body = rows.map(({ suite, mode, run, qualityRetained, costSaved }) =>
    `| ${suite} | ${mode} | ${run.n_items} | ${pct(run.accuracy)} | ${usd(run.total_cost_usd)} | ${usd(run.cost_per_correct)} | ${mode === "auto" ? pct(run.escalation_rate) : "—"} | ${ms(run.p50_latency_ms)} | ${pct(qualityRetained)} | ${pct(costSaved)} |`);
  const dates = rows.map((r) => r.run.finished_at ?? r.run.started_at).sort();
  const footer = dates.length ? `\n\n_Runs finished ${dates[0].slice(0, 10)}${dates.length > 1 && dates[dates.length - 1].slice(0, 10) !== dates[0].slice(0, 10) ? ` to ${dates[dates.length - 1].slice(0, 10)}` : ""}. Real calls through the router, real token usage and Meta list prices._` : "";
  return [head, sep, ...body].join("\n") + footer;
}

export function Benchmarks({ theme }: { theme: Theme }) {
  const q = useQuery({ queryKey: ["benchmarks"], queryFn: () => api<{ items: BenchmarkRun[] }>("/benchmarks") });
  const [copied, setCopied] = useState(false);
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorNote error={q.error} />;
  const runs = q.data?.items ?? [];
  const rows = comparison(runs);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold tracking-tight">Benchmarks</h1>
        {rows.length > 0 && (
          <button className="btn-ghost px-3 py-1.5 text-xs" onClick={async () => {
            try { await navigator.clipboard.writeText(toMarkdown(rows)); setCopied(true); window.setTimeout(() => setCopied(false), 1600); } catch { /* clipboard blocked */ }
          }}>{copied ? "Copied" : "Copy as Markdown"}</button>
        )}
      </div>

      {runs.length === 0 ? (
        <Card>
          <EmptyState title="No benchmark runs yet">
            Run real benchmarks against this router, e.g. <code className="rounded bg-zinc-100 px-1 dark:bg-zinc-800">make bench</code> or{" "}
            <code className="rounded bg-zinc-100 px-1 dark:bg-zinc-800">python -m bench.cli run --suite gsm8k --n 100 --modes ember_only,escalate_only,auto</code>.
            Use <code className="rounded bg-zinc-100 px-1 dark:bg-zinc-800">estimate</code> first to see the projected cost.
          </EmptyState>
        </Card>
      ) : (
        <>
          <Card title="Comparison (latest finished run per suite and mode)">
            <div className="-mx-4 -my-4 overflow-x-auto">
              <table className="w-full">
                <thead><tr className="border-b border-zinc-100 dark:border-zinc-800">
                  {["Suite", "Mode", "N", "Accuracy", "Total cost", "Cost / correct", "Escalation", "p50", "Quality retained", "Cost saved"].map((h, i) => (
                    <th key={h} className={`th ${i >= 2 ? "text-right" : ""}`}>{h}</th>
                  ))}
                </tr></thead>
                <tbody>
                  {rows.map(({ suite, mode, run, qualityRetained, costSaved }) => (
                    <tr key={run.id} className="border-b border-zinc-50 last:border-0 dark:border-zinc-800/60">
                      <td className="td font-medium">{suite}</td>
                      <td className="td"><ModeTag mode={mode} theme={theme} /></td>
                      <td className="td text-right">{int(run.n_items)}</td>
                      <td className="td text-right">{pct(run.accuracy)}</td>
                      <td className="td text-right">{usd(run.total_cost_usd)}</td>
                      <td className="td text-right">{usd(run.cost_per_correct)}</td>
                      <td className="td text-right">{mode === "auto" ? pct(run.escalation_rate) : "—"}</td>
                      <td className="td text-right">{ms(run.p50_latency_ms)}</td>
                      <td className="td text-right">{pct(qualityRetained)}</td>
                      <td className={`td text-right ${costSaved !== null && costSaved < 0 ? "text-red-600 dark:text-red-400" : ""}`}>{pct(costSaved)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          {[...new Set(rows.map((r) => r.suite))].map((suite) => (
            <SuiteCharts key={suite} suite={suite} rows={rows.filter((r) => r.suite === suite)} theme={theme} />
          ))}

          <Card title="All runs">
            <div className="-mx-4 -my-4 overflow-x-auto">
              <table className="w-full">
                <thead><tr className="border-b border-zinc-100 dark:border-zinc-800">
                  <th className="th">Started</th><th className="th">Suite</th><th className="th">Mode</th><th className="th">Status</th>
                  <th className="th text-right">N</th><th className="th text-right">Accuracy</th><th className="th text-right">Cost</th><th className="th">Notes</th>
                </tr></thead>
                <tbody>
                  {runs.map((r) => (
                    <tr key={r.id} className="border-b border-zinc-50 last:border-0 dark:border-zinc-800/60">
                      <td className="td whitespace-nowrap text-zinc-500">{when(r.started_at)}</td>
                      <td className="td">{r.suite}</td><td className="td">{r.mode}</td>
                      <td className={`td ${r.status === "aborted" ? "text-amber-700 dark:text-amber-400" : ""}`}>{r.status}</td>
                      <td className="td text-right">{int(r.n_items)}</td><td className="td text-right">{pct(r.accuracy)}</td>
                      <td className="td text-right">{usd(r.total_cost_usd)}</td>
                      <td className="td max-w-xs truncate text-zinc-500" title={r.notes ?? ""}>{r.notes ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}

function ModeTag({ mode, theme }: { mode: Mode; theme: Theme }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-sm">
      <span className="h-2.5 w-2.5 rounded-sm" style={{ background: chartColors[theme].modes[mode] }} />{mode}
    </span>
  );
}

function SuiteCharts({ suite, rows, theme }: { suite: string; rows: Row[]; theme: Theme }) {
  const c = chartColors[theme];
  const metrics: { key: string; title: string; value: (r: Row) => number | null; fmt: (v: number) => string }[] = [
    { key: "acc", title: "Accuracy", value: (r) => r.run.accuracy, fmt: (v) => pct(v) },
    { key: "cost", title: "Total cost", value: (r) => r.run.total_cost_usd, fmt: usd },
    { key: "cpc", title: "Cost per correct answer", value: (r) => r.run.cost_per_correct, fmt: usd },
  ];
  return (
    <Card title={`${suite}: by mode`}>
      <div className="grid gap-6 md:grid-cols-3">
        {metrics.map((m) => {
          const data = rows.map((r) => ({ mode: r.mode, value: m.value(r), fill: c.modes[r.mode] }));
          return (
            <figure key={m.key}>
              <figcaption className="label mb-2">{m.title}</figcaption>
              <div className="h-48">
                <ResponsiveContainer>
                  <BarChart data={data} margin={{ top: 18, right: 8, bottom: 0, left: 0 }} barCategoryGap="28%">
                    <CartesianGrid stroke={c.grid} vertical={false} />
                    <XAxis dataKey="mode" tick={{ fontSize: 11 }} stroke={c.axis} tickLine={false} axisLine={{ stroke: c.grid }} />
                    <YAxis hide domain={[0, "auto"]} />
                    <Tooltip cursor={{ fill: c.grid, opacity: 0.4 }} formatter={(v: number) => [m.fmt(v), m.title]}
                      contentStyle={{ fontSize: 12, borderRadius: 8 }} />
                    <Bar dataKey="value" radius={[4, 4, 0, 0]} isAnimationActive={false}>
                      <LabelList dataKey="value" position="top" className="fill-zinc-700 dark:fill-zinc-200"
                        formatter={(v: number | null) => (v === null ? "—" : m.fmt(v))} style={{ fontSize: 11 }} />
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </figure>
          );
        })}
      </div>
    </Card>
  );
}
