import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Card, ErrorNote, Spinner } from "../components/ui";
import { api, type Config } from "../lib/api";
import { pct, usd } from "../lib/format";

export function Settings() {
  const q = useQuery({ queryKey: ["config"], queryFn: () => api<Config>("/config") });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorNote error={q.error} />;
  const c = q.data!;
  const base = `${window.location.origin}/v1`;
  const snippet = `from openai import OpenAI

client = OpenAI(
    base_url="${base}",   # was https://api.openai.com/v1
    api_key="<your router key>",
)
r = client.chat.completions.with_raw_response.create(
    model="budget-router",
    messages=[{"role": "user", "content": "Summarize: ..."}],
)
print(r.headers["x-router-route"], r.headers["x-router-saved-usd"])`;

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold tracking-tight">Settings <span className="text-sm font-normal text-zinc-500">read-only</span></h1>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Routing">
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
            <Row k="Primary model" v={<code>{c.ember_model}</code>} />
            <Row k="Escalation model" v={<code>{c.escalation_model}</code>} />
            <Row k="Escalation strategy" v={c.escalation_strategy} />
            <Row k="Counterfactual model" v={<code>{c.counterfactual_model}</code>} />
            <Row k="Self-grade threshold" v={<span className="tabular-nums">{c.self_grade_threshold}</span>} />
            <Row k="Verifier reasoning effort" v={c.verifier_reasoning_effort} />
            <Row k="Default max_tokens" v={<span className="tabular-nums">{c.default_max_tokens}</span>} />
            <Row k="Cache TTL" v={<span className="tabular-nums">{c.cache_ttl_seconds / 3600} h</span>} />
            <Row k="Rate limit" v={<span className="tabular-nums">{c.rate_limit_per_minute} req/min per key</span>} />
          </dl>
        </Card>
        <Card title="Budget">
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
            <Row k="Total limit" v={<span className="tabular-nums">{usd(c.budget_limit_usd)}</span>} />
            <Row k="Effective limit now" v={<span className="tabular-nums">{usd(c.effective_limit_usd)}{c.app_env === "development" && ` (development cap ${usd(c.dev_spend_limit_usd)})`}</span>} />
            <Row k="Warning at" v={pct(c.budget_warn_fraction, 0)} />
            <Row k="Environment" v={c.app_env} />
            {c.demo_mode && <Row k="Demo mode" v={<span className="font-medium text-amber-700 dark:text-amber-400">on: simulated upstream, synthetic data</span>} />}
          </dl>
        </Card>
      </div>

      <Card title="Prices">
        <p className="mb-3 text-sm text-zinc-600 dark:text-zinc-400">
          USD per 1M tokens from <a className="text-emerald-700 underline dark:text-emerald-400" href={c.pricing.source} target="_blank" rel="noreferrer">{c.pricing.source}</a>, checked {c.pricing.checked_at}.
        </p>
        <div className="-mx-4 -mb-4 overflow-x-auto">
          <table className="w-full">
            <thead><tr className="border-b border-zinc-100 dark:border-zinc-800">
              <th className="th">Model</th><th className="th text-right">Input</th><th className="th text-right">Cached input</th>
              <th className="th text-right">Output</th><th className="th">Long context</th>
            </tr></thead>
            <tbody>
              {Object.entries(c.pricing.models).map(([m, p]) => (
                <tr key={m} className="border-b border-zinc-50 last:border-0 dark:border-zinc-800/60">
                  <td className="td font-mono text-xs">{m}</td>
                  <td className="td text-right">${p.input_per_mtok}</td>
                  <td className="td text-right">{p.cached_input_per_mtok === null ? "—" : `$${p.cached_input_per_mtok}`}</td>
                  <td className="td text-right">${p.output_per_mtok}</td>
                  <td className="td text-zinc-500">{p.long_context
                    ? `> ${p.long_context.threshold_input_tokens.toLocaleString()} input tokens: $${p.long_context.input_per_mtok} / $${p.long_context.cached_input_per_mtok} / $${p.long_context.output_per_mtok} (whole request)`
                    : "no premium"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card title="Integrate in two lines" action={<CopyButton text={snippet} />}>
        <pre className="overflow-x-auto rounded-lg bg-zinc-950 p-4 font-mono text-xs leading-relaxed text-zinc-100">{snippet}</pre>
      </Card>
    </div>
  );
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (<><dt className="text-zinc-500">{k}</dt><dd className="text-zinc-900 dark:text-zinc-100">{v}</dd></>);
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button className="btn-ghost px-3 py-1 text-xs" onClick={async () => {
      try { await navigator.clipboard.writeText(text); setDone(true); window.setTimeout(() => setDone(false), 1500); } catch { /* blocked */ }
    }}>{done ? "Copied" : "Copy snippet"}</button>
  );
}
