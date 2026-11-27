import { useEffect, type ReactNode } from "react";

import type { Route } from "../lib/api";
import { usd } from "../lib/format";

export function Card({ title, action, children, className = "" }: {
  title?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || action) && (
        <header className="flex items-center justify-between gap-4 border-b border-zinc-100 px-4 py-3 dark:border-zinc-800">
          <h2 className="text-sm font-semibold text-zinc-800 dark:text-zinc-100">{title}</h2>
          {action}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Kpi({ label, value, hint, tone = "neutral" }: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "neutral" | "good" | "bad";
}) {
  const color =
    tone === "good" ? "text-emerald-700 dark:text-emerald-400"
      : tone === "bad" ? "text-red-600 dark:text-red-400"
        : "text-zinc-900 dark:text-zinc-50";
  return (
    <div className="card px-4 py-3">
      <div className="label">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums tracking-tight ${color}`}>{value}</div>
      {hint && <div className="mt-0.5 text-xs text-zinc-500 tabular-nums dark:text-zinc-400">{hint}</div>}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-zinc-300 px-6 py-10 text-center dark:border-zinc-700">
      <div className="text-sm font-medium text-zinc-700 dark:text-zinc-200">{title}</div>
      {children && <div className="max-w-md text-sm text-zinc-500 dark:text-zinc-400">{children}</div>}
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  return (
    <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
      {error instanceof Error ? error.message : String(error)}
    </div>
  );
}

const ROUTE_STYLE: Record<Route, string> = {
  ember: "bg-emerald-50 text-emerald-800 ring-emerald-200 dark:bg-emerald-950/50 dark:text-emerald-300 dark:ring-emerald-900",
  escalated: "bg-zinc-100 text-zinc-800 ring-zinc-300 dark:bg-zinc-800 dark:text-zinc-200 dark:ring-zinc-700",
  escalated_unresolved: "bg-amber-50 text-amber-800 ring-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:ring-amber-900",
  cache: "bg-sky-50 text-sky-800 ring-sky-200 dark:bg-sky-950/40 dark:text-sky-300 dark:ring-sky-900",
  error: "bg-red-50 text-red-700 ring-red-200 dark:bg-red-950/40 dark:text-red-300 dark:ring-red-900",
};
const ROUTE_LABEL: Record<Route, string> = {
  ember: "Ember",
  escalated: "Escalated",
  escalated_unresolved: "Unresolved",
  cache: "Cache",
  error: "Error",
};

export function RouteBadge({ route }: { route: Route | null }) {
  if (!route) return <span className="text-zinc-400">—</span>;
  return (
    <span className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${ROUTE_STYLE[route]}`}>
      {ROUTE_LABEL[route]}
    </span>
  );
}

export function CheckBadge({ name, passed }: { name: string | null; passed: boolean | null }) {
  if (!name) return <span className="text-zinc-400">—</span>;
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-zinc-700 dark:text-zinc-300">
      <span aria-hidden className={passed ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>
        {passed ? "✓" : "✕"}
      </span>
      {name}
      <span className="sr-only">{passed ? "passed" : "failed"}</span>
    </span>
  );
}

/** Saved amount: emerald when positive, red when negative (shown honestly), with an "est." tag. */
export function Saved({ value, estimate }: { value: number | null; estimate?: boolean | null }) {
  if (value === null) return <span className="text-zinc-400">—</span>;
  const color = value < 0 ? "text-red-600 dark:text-red-400" : value > 0 ? "text-emerald-700 dark:text-emerald-400" : "";
  return (
    <span className={`tabular-nums ${color}`}>
      {usd(value)}
      {estimate && <span className="ml-1 text-[10px] font-medium uppercase tracking-wide text-zinc-400" title="Counterfactual estimated from this request's tokens at the bigger model's prices">est.</span>}
    </span>
  );
}

export function Spinner({ className = "" }: { className?: string }) {
  return (
    <span className={`inline-block h-4 w-4 animate-spin rounded-full border-2 border-current border-r-transparent ${className}`} aria-label="Loading" />
  );
}

export function Drawer({ open, onClose, title, children }: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  children: ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true">
      <button className="absolute inset-0 bg-zinc-950/30 backdrop-blur-[1px]" onClick={onClose} aria-label="Close" />
      <aside className="relative h-full w-full max-w-2xl overflow-y-auto border-l border-zinc-200 bg-white shadow-xl dark:border-zinc-800 dark:bg-zinc-900">
        <header className="sticky top-0 z-10 flex items-center justify-between border-b border-zinc-100 bg-white/95 px-6 py-4 backdrop-blur dark:border-zinc-800 dark:bg-zinc-900/95">
          <h2 className="text-sm font-semibold">{title}</h2>
          <button className="btn-ghost px-2 py-1" onClick={onClose}>Close</button>
        </header>
        <div className="space-y-6 p-6">{children}</div>
      </aside>
    </div>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="label">{label}</span>
      {children}
    </label>
  );
}
