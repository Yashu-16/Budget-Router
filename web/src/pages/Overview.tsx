import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { BudgetMeter } from "../components/BudgetMeter";
import { CostChart } from "../components/CostChart";
import { Card, CheckBadge, EmptyState, ErrorNote, Kpi, RouteBadge, Saved } from "../components/ui";
import { api, type Page, type RequestRow, type Stats, type TimePoint } from "../lib/api";
import { ago, int, ms, pct, usd } from "../lib/format";
import type { Theme } from "../lib/theme";

const WINDOWS = [
  { id: "all", label: "All time" },
  { id: "24h", label: "24 h" },
  { id: "1h", label: "1 h" },
] as const;

export function Overview({ theme, fresh, onOpen }: { theme: Theme; fresh: Set<string>; onOpen: (id: string) => void }) {
  const [window, setWindow] = useState<(typeof WINDOWS)[number]["id"]>("all");
  const [bucket, setBucket] = useState<"minute" | "hour">("minute");
  const stats = useQuery({ queryKey: ["stats", window], queryFn: () => api<Stats>(`/stats?window=${window}`) });
  const series = useQuery({
    queryKey: ["timeseries", bucket],
    queryFn: () => api<{ points: TimePoint[] }>(`/timeseries?bucket=${bucket}`),
  });
  const feed = useQuery({ queryKey: ["feed"], queryFn: () => api<Page<RequestRow>>("/requests?limit=20") });

  if (stats.error) return <ErrorNote error={stats.error} />;
  const s = stats.data;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold tracking-tight">Overview</h1>
        <Segmented value={window} onChange={setWindow} options={WINDOWS} />
      </div>

      {s && <BudgetMeter budget={s.budget} />}

      {s && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Kpi label="Total saved" value={usd(s.saved_usd)} tone={s.saved_usd < 0 ? "bad" : s.saved_usd > 0 ? "good" : "neutral"}
            hint={s.requests ? `vs ${usd(s.counterfactual_cost_usd)} on the big model` : "no requests yet"} />
          <Kpi label="Savings" value={pct(s.savings_pct)}
            hint={s.estimated_counterfactual_share !== null ? `${pct(s.estimated_counterfactual_share, 0)} of baselines estimated` : undefined} />
          <Kpi label="Requests" value={int(s.requests)} hint={s.errors ? `${int(s.errors)} errors` : undefined} />
          <Kpi label="Ember-handled" value={pct(s.ember_handled_pct)} hint="answered by Ember alone" />
          <Kpi label="Escalation rate" value={pct(s.escalation_rate)} hint="of requests that were checked" />
          <Kpi label="Cache hit rate" value={pct(s.cache_hit_rate)} />
          <Kpi label="p50 latency" value={ms(s.p50_latency_ms)} />
          <Kpi label="Cost / 1k requests" value={usd(s.cost_per_1k_requests_usd)} />
        </div>
      )}

      <Card
        title="Cumulative cost: actual vs. all-on-the-big-model"
        action={<Segmented value={bucket} onChange={setBucket} options={[{ id: "minute", label: "Minute" }, { id: "hour", label: "Hour" }]} />}
      >
        {series.data && series.data.points.length > 0 ? (
          <CostChart points={series.data.points} theme={theme} />
        ) : (
          <EmptyState title="No requests yet">
            Send one from the Playground, or point your OpenAI SDK at this URL. The band between the lines will show what you saved.
          </EmptyState>
        )}
      </Card>

      {s && (
        <div className="grid gap-6 lg:grid-cols-2">
          <Card title="Route breakdown">
            {s.requests === 0 ? <EmptyState title="No routed requests yet" /> : <RouteBars stats={s} />}
          </Card>
          <Card title="Top check failure reasons">
            {s.top_failure_reasons.length === 0 ? (
              <EmptyState title="No failed checks yet">When Ember's answer fails a check, the reason shows up here.</EmptyState>
            ) : (
              <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
                {s.top_failure_reasons.map((f) => (
                  <li key={f.check + f.reason} className="flex items-center justify-between gap-4 py-2 text-sm">
                    <span className="min-w-0">
                      <span className="mr-2 rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-xs dark:bg-zinc-800">{f.check}</span>
                      <span className="text-zinc-700 dark:text-zinc-300">{f.reason}</span>
                    </span>
                    <span className="tabular-nums text-zinc-500">{int(f.count)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}

      <Card title={<span className="flex items-center gap-2">Live feed <span className="text-xs font-normal text-zinc-500">last 20</span></span>}>
        {feed.data && feed.data.items.length > 0 ? (
          <div className="-mx-4 -my-4 overflow-x-auto">
            <table className="w-full">
              <thead><tr className="border-b border-zinc-100 dark:border-zinc-800">
                <th className="th">When</th><th className="th">Prompt</th><th className="th">Route</th><th className="th">Check</th>
                <th className="th text-right">Cost</th><th className="th text-right">Saved</th><th className="th text-right">Latency</th>
              </tr></thead>
              <tbody>
                {feed.data.items.map((r) => (
                  <tr key={r.id} onClick={() => onOpen(r.id)}
                    className={`cursor-pointer border-b border-zinc-50 last:border-0 hover:bg-zinc-50 dark:border-zinc-800/60 dark:hover:bg-zinc-800/40 ${fresh.has(r.id) ? "flash" : ""}`}>
                    <td className="td whitespace-nowrap text-zinc-500">{ago(r.created_at)}</td>
                    <td className="td max-w-[22rem] truncate text-zinc-700 dark:text-zinc-300">{r.prompt_preview || <i className="text-zinc-400">empty</i>}</td>
                    <td className="td"><RouteBadge route={r.route} /></td>
                    <td className="td"><CheckBadge name={r.check_name} passed={r.check_passed} /></td>
                    <td className="td text-right">{usd(r.actual_cost_usd)}</td>
                    <td className="td text-right"><Saved value={r.saved_usd} estimate={r.counterfactual_is_estimate} /></td>
                    <td className="td text-right text-zinc-500">{ms(r.latency_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyState title="No requests yet">Send one from the Playground or point your OpenAI SDK at this URL.</EmptyState>
        )}
      </Card>
    </div>
  );
}

function RouteBars({ stats }: { stats: Stats }) {
  const rows = [
    { key: "ember", label: "Ember", value: stats.routes.ember, color: "bg-emerald-500" },
    { key: "escalated", label: "Escalated", value: stats.routes.escalated, color: "bg-zinc-500" },
    { key: "escalated_unresolved", label: "Unresolved", value: stats.routes.escalated_unresolved, color: "bg-amber-500" },
    { key: "cache", label: "Cache", value: stats.routes.cache, color: "bg-sky-500" },
  ];
  const max = Math.max(...rows.map((r) => r.value), 1);
  return (
    <ul className="space-y-3">
      {rows.map((r) => (
        <li key={r.key} className="grid grid-cols-[6.5rem_1fr_5.5rem] items-center gap-3 text-sm" title={`${r.label}: ${r.value}`}>
          <span className="text-zinc-700 dark:text-zinc-300">{r.label}</span>
          <span className="h-2 rounded-full bg-zinc-100 dark:bg-zinc-800">
            <span className={`block h-full rounded-full ${r.color}`} style={{ width: `${(r.value / max) * 100}%` }} />
          </span>
          <span className="text-right tabular-nums text-zinc-600 dark:text-zinc-400">
            {int(r.value)} <span className="text-zinc-400">· {pct(stats.requests ? r.value / stats.requests : null, 0)}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

export function Segmented<T extends string>({ value, onChange, options }: {
  value: T;
  onChange: (v: T) => void;
  options: readonly { id: T; label: string }[];
}) {
  return (
    <div className="inline-flex rounded-lg border border-zinc-200 bg-white p-0.5 text-xs dark:border-zinc-700 dark:bg-zinc-900">
      {options.map((o) => (
        <button key={o.id} onClick={() => onChange(o.id)}
          className={`rounded-md px-2.5 py-1 font-medium transition ${value === o.id ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900" : "text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"}`}>
          {o.label}
        </button>
      ))}
    </div>
  );
}
