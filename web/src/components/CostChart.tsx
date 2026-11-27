import { Area, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { TimePoint } from "../lib/api";
import { usd } from "../lib/format";
import { chartColors, type Theme } from "../lib/theme";

interface Row {
  ts: number;
  actual: number;
  counterfactual: number;
  savings: [number, number];
}

function tick(ts: number, span: number): string {
  const d = new Date(ts);
  if (span > 10 * 86400_000) return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  if (span > 36 * 3600_000) {
    return `${d.toLocaleDateString(undefined, { month: "short", day: "numeric" })} ${d.toLocaleTimeString(undefined, { hour: "2-digit" })}`;
  }
  return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

/** Cumulative actual vs counterfactual cost; the shaded band between them is the savings. */
export function CostChart({ points, theme }: { points: TimePoint[]; theme: Theme }) {
  const c = chartColors[theme];
  const rows: Row[] = points.map((p) => ({
    ts: new Date(p.t).getTime(),
    actual: p.cum_actual_usd,
    counterfactual: p.cum_counterfactual_usd,
    savings: [Math.min(p.cum_actual_usd, p.cum_counterfactual_usd), Math.max(p.cum_actual_usd, p.cum_counterfactual_usd)],
  }));
  // A single bucket can't draw a line: anchor it at zero one minute earlier.
  if (rows.length === 1) rows.unshift({ ts: rows[0].ts - 60_000, actual: 0, counterfactual: 0, savings: [0, 0] });
  const span = rows.length ? rows[rows.length - 1].ts - rows[0].ts : 0;
  const last = rows[rows.length - 1];

  return (
    <figure className="space-y-2">
      <div className="h-72 w-full">
        <ResponsiveContainer>
          <ComposedChart data={rows} margin={{ top: 8, right: 96, bottom: 0, left: 8 }}>
            <CartesianGrid stroke={c.grid} vertical={false} />
            <XAxis
              dataKey="ts" type="number" scale="time" domain={["dataMin", "dataMax"]}
              tickFormatter={(v: number) => tick(v, span)} stroke={c.axis} tick={{ fontSize: 11 }}
              tickLine={false} axisLine={{ stroke: c.grid }} minTickGap={48}
            />
            <YAxis
              stroke={c.axis} tick={{ fontSize: 11 }} tickLine={false} axisLine={false} width={72}
              tickFormatter={(v: number) => usd(v)}
            />
            <Tooltip
              cursor={{ stroke: c.axis, strokeDasharray: "3 3" }}
              content={({ active, payload }) => {
                if (!active || !payload?.length) return null;
                const r = payload[0].payload as Row;
                return (
                  <div className="rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs shadow-sm tabular-nums dark:border-zinc-700 dark:bg-zinc-900">
                    <div className="mb-1 font-medium text-zinc-700 dark:text-zinc-200">{new Date(r.ts).toLocaleString()}</div>
                    <div className="flex items-center gap-2"><Swatch color={c.counterfactual} />Would have paid <b className="ml-auto pl-3">{usd(r.counterfactual)}</b></div>
                    <div className="flex items-center gap-2"><Swatch color={c.actual} />Actually paid <b className="ml-auto pl-3">{usd(r.actual)}</b></div>
                    <div className="mt-1 border-t border-zinc-100 pt-1 dark:border-zinc-800">Saved <b className="float-right pl-3">{usd(r.counterfactual - r.actual)}</b></div>
                  </div>
                );
              }}
            />
            <Legend verticalAlign="top" align="left" height={28} iconType="plainline"
              formatter={(v: string) => <span className="text-xs text-zinc-600 dark:text-zinc-300">{v}</span>} />
            <Area dataKey="savings" name="Savings" stroke="none" fill={c.savingsFill} fillOpacity={0.12}
              isAnimationActive={false} activeDot={false} legendType="rect" />
            <Line dataKey="counterfactual" name="Would have paid (all on big model)" stroke={c.counterfactual}
              strokeWidth={2} dot={false} activeDot={{ r: 4, stroke: c.surface, strokeWidth: 2 }}
              isAnimationActive={false}
              label={endLabel(rows.length, last ? usd(last.counterfactual) : "")} />
            <Line dataKey="actual" name="Actually paid" stroke={c.actual} strokeWidth={2} dot={false}
              activeDot={{ r: 4, stroke: c.surface, strokeWidth: 2 }} isAnimationActive={false}
              label={endLabel(rows.length, last ? usd(last.actual) : "")} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </figure>
  );
}

function Swatch({ color }: { color: string }) {
  return <span className="inline-block h-0.5 w-3 rounded" style={{ background: color }} />;
}

// Direct label on the final point of each line only (selective labeling).
function endLabel(n: number, text: string) {
  return function Label(props: { x?: number; y?: number; index?: number }) {
    if (props.index !== n - 1 || props.x === undefined || props.y === undefined) return <g />;
    return (
      <text x={props.x + 8} y={props.y} dy={4} fontSize={11} className="fill-zinc-700 dark:fill-zinc-200 tabular-nums">
        {text}
      </text>
    );
  };
}
