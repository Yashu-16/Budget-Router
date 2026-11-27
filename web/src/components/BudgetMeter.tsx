import type { Budget } from "../lib/api";
import { pct, usd } from "../lib/format";

export function BudgetMeter({ budget }: { budget: Budget }) {
  const used = Math.min(budget.fraction_used, 1);
  const warn = budget.warning;
  const over = budget.fraction_used >= 1;
  const bar = over ? "bg-red-500" : warn ? "bg-amber-500" : "bg-emerald-500";
  return (
    <div className="card p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <div className="label">Budget</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums tracking-tight">
            {usd(budget.spent_usd)} <span className="text-base font-normal text-zinc-500">of {usd(budget.limit_usd)}</span>
          </div>
        </div>
        <div className="text-right text-sm tabular-nums text-zinc-600 dark:text-zinc-400">
          <div><span className="font-medium text-zinc-900 dark:text-zinc-100">{usd(budget.remaining_usd)}</span> remaining</div>
          <div>{pct(budget.fraction_used)} used{budget.reserved_usd > 0 && ` · ${usd(budget.reserved_usd)} in flight`}</div>
        </div>
      </div>
      <div
        className="mt-3 h-2.5 overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800"
        role="meter"
        aria-valuemin={0}
        aria-valuemax={budget.limit_usd}
        aria-valuenow={budget.spent_usd}
        aria-label="Budget used"
      >
        <div className={`h-full rounded-full transition-[width] duration-500 ${bar}`} style={{ width: `${Math.max(used * 100, used > 0 ? 0.6 : 0)}%` }} />
      </div>
      {warn && (
        <div className="mt-2 flex items-center gap-1.5 text-xs font-medium text-amber-700 dark:text-amber-400">
          <span aria-hidden>▲</span> {over ? "Budget exhausted: new upstream calls are refused (402)." : `Past the ${pct(budget.warn_fraction, 0)} warning threshold.`}
        </div>
      )}
    </div>
  );
}
