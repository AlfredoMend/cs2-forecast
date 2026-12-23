"use client";

import {
  CartesianGrid, ErrorBar, Line, LineChart, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis,
} from "recharts";
import type { Bin, Snapshot } from "@/lib/types";
import { pct, stamp } from "@/lib/format";

const MARK = "#2fbf7f";
const REST = "#7d8a84";
const GRID = "#262d2a";
const TEXT = { fill: "#a9b4af", fontSize: 12 };
const AXIS = { tick: TEXT, stroke: GRID, tickLine: false } as const;

function Tip({ lines }: { lines: (string | null)[] }) {
  return (
    <div className="rounded border border-line bg-raised px-3 py-2 text-sm text-ink shadow-lg">
      {lines.filter(Boolean).map((l, i) => <p key={i} className={i ? "text-soft" : "font-medium"}>{l}</p>)}
    </div>
  );
}

/** Predicted chance against how often it came true. Points on the dashed line are perfectly calibrated. */
export function CalibrationChart({ bins }: { bins: Bin[] }) {
  const data = bins.filter((b) => b.n > 0).map((b) => ({ ...b, err: 1.96 * b.se }));
  return (
    <div className="h-72" role="img" aria-label="Calibration chart. The same numbers are in the table below it.">
      <ResponsiveContainer width="100%" height="100%">
        <ScatterChart margin={{ top: 8, right: 16, bottom: 24, left: 4 }}>
          <CartesianGrid stroke={GRID} />
          <XAxis type="number" dataKey="predicted" domain={[0, 1]} ticks={[0, 0.25, 0.5, 0.75, 1]} tickFormatter={(v) => pct(v, 0)} {...AXIS}
            label={{ value: "Predicted chance of winning", position: "bottom", offset: 4, ...TEXT }} />
          <YAxis type="number" dataKey="actual" domain={[0, 1]} ticks={[0, 0.25, 0.5, 0.75, 1]} tickFormatter={(v) => pct(v, 0)} width={44} allowDataOverflow {...AXIS} />
          <ReferenceLine segment={[{ x: 0, y: 0 }, { x: 1, y: 1 }]} stroke={REST} strokeDasharray="4 4" strokeWidth={1.5} />
          <Tooltip cursor={false} isAnimationActive={false}
            content={({ active, payload }) => {
              const b = active && (payload?.[0]?.payload as Bin | undefined);
              return b ? <Tip lines={[`${pct(b.actual)} won`, `${pct(b.predicted)} predicted`, `${b.n} matches`]} /> : null;
            }} />
          <Scatter data={data} fill={MARK} isAnimationActive={false} shape={(p: { cx?: number; cy?: number }) => <circle cx={p.cx} cy={p.cy} r={5} fill={MARK} stroke="#141817" strokeWidth={2} />}>
            <ErrorBar dataKey="err" direction="y" width={0} stroke={MARK} strokeOpacity={0.5} strokeWidth={2} />
          </Scatter>
        </ScatterChart>
      </ResponsiveContainer>
    </div>
  );
}

export interface BarRow {
  name: string;
  value: number;
  label: string;
  strong?: boolean;
}

/** Horizontal bars from zero with the value written beside each. Zero and negative values get no bar. */
export function Bars({ rows, label }: { rows: BarRow[]; label: string }) {
  const top = Math.max(...rows.map((r) => r.value));
  return (
    <ul aria-label={label} className="grid gap-3 text-sm">
      {rows.map((r) => (
        <li key={r.name} className="grid grid-cols-[8.5rem_1fr] items-center gap-3 sm:grid-cols-[11rem_1fr]">
          <span className="text-soft">{r.name}</span>
          <span className="flex items-center gap-2">
            <span className="h-4 rounded-r" style={{ width: `${Math.max(0, r.value / top) * 75}%`, background: r.strong ? MARK : REST }} />
            <span>{r.label}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

/** How the estimate moved between the first forecast and the start of the match. */
export function Timeline({ snapshots, team }: { snapshots: Snapshot[]; team: string }) {
  const data = snapshots.filter((s) => s.prob_a != null).map((s) => ({ t: Date.parse(s.created_at), p: s.prob_a!, trigger: s.trigger, at: s.created_at }));
  if (data.length < 2) return null;
  return (
    <div className="h-52" role="img" aria-label={`Win probability of ${team} over time. The same numbers are listed below.`}>
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis type="number" dataKey="t" domain={["dataMin", "dataMax"]} scale="time" minTickGap={48} {...AXIS}
            tickFormatter={(v) => new Date(v).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })} />
          <YAxis domain={[0, 1]} ticks={[0, 0.25, 0.5, 0.75, 1]} tickFormatter={(v) => pct(v, 0)} width={44} {...AXIS} />
          <ReferenceLine y={0.5} stroke={REST} strokeDasharray="4 4" strokeWidth={1.5} />
          <Tooltip isAnimationActive={false} cursor={{ stroke: REST }}
            content={({ active, payload }) => {
              const d = active && (payload?.[0]?.payload as (typeof data)[number] | undefined);
              return d ? <Tip lines={[`${team} ${pct(d.p)}`, stamp(d.at), d.trigger]} /> : null;
            }} />
          <Line type="stepAfter" dataKey="p" stroke={MARK} strokeWidth={2} dot={{ r: 4, fill: MARK, stroke: "#141817", strokeWidth: 2 }} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
