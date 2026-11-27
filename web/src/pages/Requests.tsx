import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Card, CheckBadge, Drawer, EmptyState, ErrorNote, RouteBadge, Saved, Spinner } from "../components/ui";
import { api, type Page, type RequestDetail, type RequestRow } from "../lib/api";
import { int, ms, usd, when } from "../lib/format";

const PAGE = 25;

export function Requests({ fresh, onOpen }: { fresh: Set<string>; onOpen: (id: string) => void }) {
  const [route, setRoute] = useState("");
  const [check, setCheck] = useState("");
  const [source, setSource] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [offset, setOffset] = useState(0);

  const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
  if (route) params.set("route", route);
  if (check) params.set("check", check);
  if (source) params.set("source", source);
  if (since) params.set("since", new Date(since).toISOString());
  if (until) params.set("until", new Date(until).toISOString());

  const q = useQuery({
    queryKey: ["requests", params.toString()],
    queryFn: () => api<Page<RequestRow>>(`/requests?${params}`),
    placeholderData: keepPreviousData,
  });
  const reset = (fn: (v: string) => void) => (v: string) => { fn(v); setOffset(0); };

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold tracking-tight">Requests</h1>
      <div className="flex flex-wrap items-end gap-3">
        <Filter label="Route" value={route} onChange={reset(setRoute)}
          options={["ember", "escalated", "escalated_unresolved", "cache", "error"]} />
        <Filter label="Check" value={check} onChange={reset(setCheck)}
          options={["structural", "json_schema", "tool_calls", "python", "self_grade"]} />
        <Filter label="Source" value={source} onChange={reset(setSource)} options={["api", "playground", "benchmark"]} />
        <label className="space-y-1"><span className="label block">From</span>
          <input type="datetime-local" className="input py-1.5" value={since} onChange={(e) => reset(setSince)(e.target.value)} /></label>
        <label className="space-y-1"><span className="label block">To</span>
          <input type="datetime-local" className="input py-1.5" value={until} onChange={(e) => reset(setUntil)(e.target.value)} /></label>
      </div>

      {q.error && <ErrorNote error={q.error} />}
      <Card>
        {q.isLoading ? <Spinner /> : q.data && q.data.items.length > 0 ? (
          <>
            <div className="-mx-4 -mt-4 overflow-x-auto">
              <table className="w-full">
                <thead><tr className="border-b border-zinc-100 dark:border-zinc-800">
                  <th className="th">Time</th><th className="th">Prompt</th><th className="th">Source</th><th className="th">Route</th>
                  <th className="th">Check</th><th className="th text-right">Cost</th><th className="th text-right">Would have paid</th>
                  <th className="th text-right">Saved</th><th className="th text-right">Latency</th>
                </tr></thead>
                <tbody>
                  {q.data.items.map((r) => (
                    <tr key={r.id} onClick={() => onOpen(r.id)}
                      className={`cursor-pointer border-b border-zinc-50 hover:bg-zinc-50 dark:border-zinc-800/60 dark:hover:bg-zinc-800/40 ${fresh.has(r.id) ? "flash" : ""}`}>
                      <td className="td whitespace-nowrap text-zinc-500">{when(r.created_at)}</td>
                      <td className="td max-w-[18rem] truncate">{r.prompt_preview || <i className="text-zinc-400">empty</i>}</td>
                      <td className="td text-zinc-500">{r.source}</td>
                      <td className="td"><RouteBadge route={r.route} /></td>
                      <td className="td"><CheckBadge name={r.check_name} passed={r.check_passed} /></td>
                      <td className="td text-right">{usd(r.actual_cost_usd)}</td>
                      <td className="td text-right text-zinc-500">{usd(r.counterfactual_cost_usd)}</td>
                      <td className="td text-right"><Saved value={r.saved_usd} estimate={r.counterfactual_is_estimate} /></td>
                      <td className="td text-right text-zinc-500">{ms(r.latency_ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="flex items-center justify-between pt-4 text-sm text-zinc-500 tabular-nums">
              <span>{int(offset + 1)}–{int(Math.min(offset + PAGE, q.data.total))} of {int(q.data.total)}</span>
              <span className="flex gap-2">
                <button className="btn-ghost px-3 py-1" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</button>
                <button className="btn-ghost px-3 py-1" disabled={offset + PAGE >= q.data.total} onClick={() => setOffset(offset + PAGE)}>Next</button>
              </span>
            </div>
          </>
        ) : (
          <EmptyState title={route || check || source || since || until ? "No requests match these filters" : "No requests yet"}>
            Send one from the Playground or point your OpenAI SDK at this URL.
          </EmptyState>
        )}
      </Card>
    </div>
  );
}

function Filter({ label, value, onChange, options }: { label: string; value: string; onChange: (v: string) => void; options: string[] }) {
  return (
    <label className="space-y-1">
      <span className="label block">{label}</span>
      <select className="input py-1.5" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">All</option>
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    </label>
  );
}

export function RequestDrawer({ id, onClose }: { id: string | null; onClose: () => void }) {
  const q = useQuery({
    queryKey: ["request", id],
    queryFn: () => api<RequestDetail>(`/requests/${id}`),
    enabled: !!id,
  });
  const r = q.data?.request;
  return (
    <Drawer open={!!id} onClose={onClose} title={<span className="font-mono text-xs">{id}</span>}>
      {q.isLoading && <Spinner />}
      {q.error && <ErrorNote error={q.error} />}
      {r && q.data && (
        <>
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <RouteBadge route={r.route} />
            <span className="text-zinc-500">{when(r.created_at)}</span>
            <span className="text-zinc-500">· {r.source} · mode {r.mode}</span>
            {r.status_code && r.status_code !== 200 && <span className="text-red-600">HTTP {r.status_code}</span>}
          </div>
          <section>
            <div className="label mb-1.5">Prompt preview (first 300 chars of the last user message)</div>
            <p className="whitespace-pre-wrap rounded-lg bg-zinc-50 p-3 text-sm dark:bg-zinc-950">{r.prompt_preview || "—"}</p>
          </section>
          <section>
            <div className="label mb-1.5">Check</div>
            {r.check_name ? (
              <div className="space-y-1 text-sm">
                <CheckBadge name={r.check_name} passed={r.check_passed} />
                {r.check_confidence !== null && <span className="ml-3 text-zinc-500 tabular-nums">confidence {r.check_confidence.toFixed(2)}</span>}
                {r.check_reason && <p className="text-zinc-600 dark:text-zinc-400">{r.check_reason}</p>}
              </div>
            ) : <p className="text-sm text-zinc-500">No check ran ({r.route === "cache" ? "served from cache" : r.route === "error" ? "request failed" : `mode ${r.mode}`}).</p>}
            {r.error && <p className="mt-2 text-sm text-red-600 dark:text-red-400">{r.error}</p>}
          </section>
          <section>
            <div className="label mb-1.5">Upstream calls</div>
            {q.data.calls.length === 0 ? <p className="text-sm text-zinc-500">None (no upstream call was made).</p> : (
              <div className="overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800">
                <table className="w-full">
                  <thead><tr className="border-b border-zinc-100 dark:border-zinc-800">
                    <th className="th">Role</th><th className="th">Model</th><th className="th text-right">In</th><th className="th text-right">Cached</th>
                    <th className="th text-right">Out</th><th className="th text-right">Cost</th><th className="th text-right">Latency</th>
                  </tr></thead>
                  <tbody>
                    {q.data.calls.map((c) => (
                      <tr key={c.id} className="border-b border-zinc-50 last:border-0 dark:border-zinc-800/60">
                        <td className="td">{c.role}</td>
                        <td className="td font-mono text-xs">{c.model}</td>
                        <td className="td text-right">{int(c.prompt_tokens)}</td>
                        <td className="td text-right">{int(c.cached_tokens)}</td>
                        <td className="td text-right" title={c.reasoning_tokens !== null ? `${c.reasoning_tokens} reasoning tokens` : undefined}>
                          {int(c.completion_tokens)}</td>
                        <td className="td text-right">{usd(c.cost_usd)}{c.cost_is_estimate && <span className="ml-1 text-[10px] uppercase text-amber-600">bound</span>}</td>
                        <td className="td text-right text-zinc-500">{ms(c.latency_ms)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <section>
            <div className="label mb-1.5">Cost math</div>
            <pre className="overflow-x-auto whitespace-pre-wrap rounded-lg bg-zinc-50 p-3 font-mono text-xs leading-relaxed tabular-nums dark:bg-zinc-950">
              {q.data.cost_math.join("\n")}
            </pre>
          </section>
        </>
      )}
    </Drawer>
  );
}
