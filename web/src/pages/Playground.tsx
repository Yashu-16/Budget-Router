import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { Card, CheckBadge, EmptyState, ErrorNote, Field, RouteBadge, Saved, Spinner } from "../components/ui";
import { ApiError, api, type PlaygroundResult, type PlaygroundStep } from "../lib/api";
import { ms, usd } from "../lib/format";

// Prompt presets only fill the form: every run is a real, billed call through the router.
const PRESETS: { label: string; prompt: string; check: string; schema?: string }[] = [
  {
    label: "Easy summary",
    check: "auto",
    prompt:
      "Summarize in one sentence: A reverse proxy sits in front of backend servers and forwards client requests to them, adding TLS termination, caching, load balancing and access control without the backends needing to know.",
  },
  {
    label: "Strict JSON extraction",
    check: "auto",
    prompt:
      "Extract the invoice fields from this text as JSON: 'Invoice INV-2291 from Northwind Traders, issued 3 March 2026, total due EUR 1,284.50, payable within 30 days.'",
    schema: JSON.stringify(
      {
        type: "object",
        properties: {
          invoice_id: { type: "string", pattern: "^INV-[0-9]{4}$" },
          vendor: { type: "string", minLength: 1 },
          issued_on: { type: "string", pattern: "^[0-9]{4}-[0-9]{2}-[0-9]{2}$" },
          currency: { type: "string", enum: ["USD", "EUR", "GBP", "INR"] },
          total: { type: "number" },
          net_days: { type: "integer", minimum: 0 },
        },
        required: ["invoice_id", "vendor", "issued_on", "currency", "total", "net_days"],
        additionalProperties: false,
      },
      null,
      2,
    ),
  },
  {
    label: "Python function",
    check: "python",
    prompt:
      "Write a Python function `merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]` that merges overlapping intervals. Return only one fenced python code block.",
  },
];

interface Form {
  prompt: string;
  system: string;
  mode: string;
  check: string;
  schema: string;
  maxTokens: string;
  cache: boolean;
}

const EMPTY: Form = { prompt: "", system: "", mode: "auto", check: "auto", schema: "", maxTokens: "", cache: false };

export function Playground({ onOpen }: { onOpen: (id: string) => void }) {
  const [form, setForm] = useState<Form>(EMPTY);
  const [schemaError, setSchemaError] = useState<string | null>(null);
  const qc = useQueryClient();
  const set = <K extends keyof Form>(k: K, v: Form[K]) => setForm((f) => ({ ...f, [k]: v }));

  const run = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      api<PlaygroundResult>("/playground", { method: "POST", body: JSON.stringify(payload) }),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["stats"] }),
  });

  function submit() {
    setSchemaError(null);
    const payload: Record<string, unknown> = { prompt: form.prompt, mode: form.mode, check: form.check, cache: form.cache };
    if (form.system.trim()) payload.system = form.system;
    if (form.maxTokens) payload.max_tokens = Number(form.maxTokens);
    if (form.schema.trim()) {
      try {
        payload.response_format = { type: "json_schema", json_schema: { name: "output", schema: JSON.parse(form.schema), strict: true } };
      } catch (e) {
        setSchemaError(`Schema is not valid JSON: ${(e as Error).message}`);
        return;
      }
    }
    run.mutate(payload);
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold tracking-tight">Playground</h1>
        <div className="flex flex-wrap gap-2">
          {PRESETS.map((p) => (
            <button key={p.label} className="btn-ghost px-3 py-1 text-xs"
              onClick={() => setForm({ ...EMPTY, prompt: p.prompt, check: p.check, schema: p.schema ?? "" })}>
              {p.label}
            </button>
          ))}
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        <Card title="Request">
          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); submit(); }}>
            <Field label="Prompt">
              <textarea className="input min-h-36 font-normal" value={form.prompt} onChange={(e) => set("prompt", e.target.value)}
                placeholder="Ask anything. It goes to Muse Ember first." required />
            </Field>
            <Field label="System message (optional)">
              <input className="input" value={form.system} onChange={(e) => set("system", e.target.value)} />
            </Field>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <Field label="Mode">
                <select className="input" value={form.mode} onChange={(e) => set("mode", e.target.value)}>
                  <option value="auto">auto</option><option value="ember_only">ember_only</option><option value="escalate_only">escalate_only</option>
                </select>
              </Field>
              <Field label="Check">
                <select className="input" value={form.check} onChange={(e) => set("check", e.target.value)}>
                  {["auto", "json", "python", "self_grade", "none"].map((c) => <option key={c}>{c}</option>)}
                </select>
              </Field>
              <Field label="Max tokens">
                <input className="input tabular-nums" inputMode="numeric" value={form.maxTokens} placeholder="default"
                  onChange={(e) => set("maxTokens", e.target.value.replace(/\D/g, ""))} />
              </Field>
            </div>
            <Field label="JSON schema for response_format (optional)">
              <textarea className="input min-h-24 font-mono text-xs" value={form.schema} onChange={(e) => set("schema", e.target.value)}
                placeholder='{"type": "object", "properties": {...}}' />
            </Field>
            {schemaError && <ErrorNote error={schemaError} />}
            <div className="flex items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-sm text-zinc-600 dark:text-zinc-400">
                <input type="checkbox" checked={form.cache} onChange={(e) => set("cache", e.target.checked)} className="accent-emerald-600" />
                Allow cache hits
              </label>
              <button className="btn-primary" disabled={run.isPending || !form.prompt.trim()}>
                {run.isPending ? <><Spinner /> Routing…</> : "Send through router"}
              </button>
            </div>
          </form>
        </Card>

        <div className="space-y-6">
          <Card title="Route">
            <Pipeline pending={run.isPending} result={run.data} mode={form.mode} />
          </Card>
          <Card title="Result" action={run.data && (
            <button className="text-xs font-medium text-emerald-700 hover:underline dark:text-emerald-400" onClick={() => onOpen(run.data.request_id)}>
              Open in ledger →
            </button>
          )}>
            {run.error ? (
              <ErrorNote error={run.error instanceof ApiError && run.error.type === "budget_exceeded"
                ? `Budget guard refused the call: ${run.error.message}` : run.error} />
            ) : run.data ? <ResultView r={run.data} /> : (
              <EmptyState title="Nothing sent yet">Your answer, the route it took, the check verdict and the real cost will appear here.</EmptyState>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}

function ResultView({ r }: { r: PlaygroundResult }) {
  return (
    <div className="space-y-4 rise">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <RouteBadge route={r.route} />
        <span className="font-mono text-xs text-zinc-500">{r.model}</span>
        <span className="text-zinc-500 tabular-nums">{ms(r.latency_ms)}</span>
      </div>
      <dl className="grid grid-cols-3 gap-3 text-sm">
        <Stat label="Cost">{usd(r.actual_cost_usd)}</Stat>
        <Stat label="Would have paid">{usd(r.counterfactual_cost_usd)}</Stat>
        <Stat label="Saved"><Saved value={r.saved_usd} estimate={r.counterfactual_is_estimate} /></Stat>
      </dl>
      {r.check && (
        <div className="rounded-lg border border-zinc-200 p-3 text-sm dark:border-zinc-800">
          <CheckBadge name={r.check.name} passed={r.check.passed} />
          {r.check.confidence !== null && <span className="ml-2 text-zinc-500 tabular-nums">confidence {r.check.confidence.toFixed(2)}</span>}
          {r.check.reason && <p className="mt-1 text-zinc-600 dark:text-zinc-400">{r.check.reason}</p>}
        </div>
      )}
      <div>
        <div className="label mb-1.5">Answer</div>
        <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-lg bg-zinc-50 p-3 text-sm leading-relaxed dark:bg-zinc-950">
          {r.answer ?? (r.tool_calls ? JSON.stringify(r.tool_calls, null, 2) : "—")}
        </pre>
      </div>
    </div>
  );
}

function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="rounded-lg bg-zinc-50 px-3 py-2 dark:bg-zinc-950">
      <dt className="label">{label}</dt>
      <dd className="mt-0.5 font-semibold tabular-nums">{children}</dd>
    </div>
  );
}

type NodeState = "idle" | "active" | "pass" | "fail" | "skip";

/** Ember → Check → Escalate?, revealed step by step from the REAL steps the router took. */
function Pipeline({ pending, result, mode }: { pending: boolean; result?: PlaygroundResult; mode: string }) {
  const [shown, setShown] = useState(0);
  const steps: PlaygroundStep[] = result?.steps ?? [];

  useEffect(() => {
    setShown(0);
    if (!result) return;
    const timers = steps.map((_, i) => window.setTimeout(() => setShown(i + 1), 450 * (i + 1)));
    return () => timers.forEach(clearTimeout);
  }, [result]); // eslint-disable-line react-hooks/exhaustive-deps

  const visible = steps.slice(0, shown);
  const find = (kind: string) => visible.find((s) => s.step === kind);
  const primary = find("primary");
  const check = find("check");
  const esc = find("escalation");
  const cache = find("cache");
  const done = result && shown >= steps.length;

  let emberState: NodeState = "idle";
  let checkState: NodeState = "idle";
  let escState: NodeState = "idle";
  if (pending) emberState = mode === "escalate_only" ? "skip" : "active";
  if (pending && mode === "escalate_only") escState = "active";
  if (result) {
    if (cache) { emberState = "skip"; checkState = "skip"; escState = "skip"; }
    if (primary) emberState = "pass";
    if (check) checkState = check.passed ? "pass" : "fail";
    else if (done && !cache) checkState = "skip";
    if (esc) escState = result.route === "escalated_unresolved" ? "fail" : "pass";
    else if (done) escState = "skip";
    if (!primary && esc) emberState = "skip";
  }

  return (
    <div className="space-y-3">
      <ol className="grid grid-cols-[1fr_auto_1fr_auto_1fr] items-center gap-2">
        <Node title="Muse Ember" sub={primary ? usd(primary.cost_usd ?? 0) : "primary"} state={emberState} />
        <Arrow />
        <Node title="Check" sub={check?.name ?? "validators"} state={checkState} />
        <Arrow />
        <Node title="Escalate" sub={esc ? usd(esc.cost_usd ?? 0) : "bigger model"} state={escState} />
      </ol>
      <p className="min-h-5 text-sm text-zinc-600 dark:text-zinc-400">
        {pending && "Waiting for the real upstream response…"}
        {done && result && (cache ? "Served from the exact-match cache: $0 upstream cost."
          : result.route === "ember" ? "Ember's answer passed, so it was returned without touching the bigger model."
            : result.route === "escalated" && esc ? `Ember's answer failed ${check?.name ?? "the check"}, so the request was escalated.`
              : result.route === "escalated" ? "Escalate-only baseline: sent straight to the bigger model."
                : "Retries didn't resolve the failure; the best attempt was returned.")}
        {visible.some((s) => s.step === "budget_stop") && " The budget guard stopped verification, so Ember's answer is unverified."}
      </p>
    </div>
  );
}

function Node({ title, sub, state }: { title: string; sub: string; state: NodeState }) {
  const style: Record<NodeState, string> = {
    idle: "border-zinc-200 text-zinc-400 dark:border-zinc-800",
    active: "border-emerald-400 text-zinc-800 animate-pulse dark:text-zinc-100",
    pass: "border-emerald-500 bg-emerald-50 text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200",
    fail: "border-red-400 bg-red-50 text-red-800 dark:bg-red-950/40 dark:text-red-200",
    skip: "border-dashed border-zinc-200 text-zinc-400 dark:border-zinc-800",
  };
  const icon = { idle: "", active: "…", pass: "✓", fail: "✕", skip: "–" }[state];
  return (
    <li className={`rounded-lg border px-3 py-2 text-center transition-colors duration-300 ${style[state]}`}>
      <div className="text-sm font-medium">{icon && <span aria-hidden className="mr-1">{icon}</span>}{title}</div>
      <div className="truncate text-xs tabular-nums opacity-80">{sub}</div>
    </li>
  );
}

function Arrow() {
  return <span aria-hidden className="text-zinc-300 dark:text-zinc-600">→</span>;
}
