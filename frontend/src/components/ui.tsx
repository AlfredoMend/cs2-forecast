"use client";

import { useState } from "react";
import type { Loaded } from "@/lib/api";
import type { Level, Prediction, Team } from "@/lib/types";
import { pct } from "@/lib/format";

export function Panel({ title, note, children, className = "" }: { title?: string; note?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={`rounded-lg border border-line bg-panel p-4 sm:p-5 ${className}`}>
      {title && <h2 className="font-display text-xl font-semibold leading-tight">{title}</h2>}
      {note && <p className="mt-1 max-w-prose text-sm text-soft">{note}</p>}
      <div className={title ? "mt-4" : ""}>{children}</div>
    </section>
  );
}

export function TeamLogo({ team, size = 36 }: { team: Team; size?: number }) {
  const [failed, setFailed] = useState(false);
  const initials = team.name.replace(/^(team|the)\s+/i, "").split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
  if (!team.logo || failed) {
    return (
      <span aria-hidden="true" style={{ width: size, height: size, fontSize: size * 0.4 }}
        className="grid shrink-0 place-items-center rounded bg-raised font-display font-semibold text-soft">
        {initials}
      </span>
    );
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element -- remote logos on a static site; there is no image optimiser
    <img src={encodeURI(decodeURI(team.logo))} alt="" width={size} height={size} loading="lazy" onError={() => setFailed(true)}
      style={{ width: size, height: size }} className="shrink-0 object-contain [filter:drop-shadow(0_0_1px_rgb(255_255_255/0.75))]" />
  );
}

const DOTS: Record<Level, number> = { High: 3, Medium: 2, Low: 1 };

export function Confidence({ level }: { level: Level }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap" title="How much evidence stands behind the estimate. It does not say how likely the favorite is to win.">
      <span aria-hidden="true" className="flex gap-0.5">
        {[1, 2, 3].map((i) => <span key={i} className={`h-2.5 w-1 rounded-sm ${i <= DOTS[level] ? "bg-soft" : "bg-line"}`} />)}
      </span>
      {level} confidence
    </span>
  );
}

/** Win probability split. Green is always the predicted winner; the light band shows the plausible range. */
export function ProbabilityBar({ p, thick = false }: { p: Prediction; thick?: boolean }) {
  if (p.prob_a == null || p.low == null || p.high == null) return null;
  const a = p.prob_a * 100;
  return (
    <div className="relative" role="img" aria-label={`Win probability split ${pct(p.prob_a)} to ${pct(p.prob_b)}, plausible range ${pct(p.low, 0)} to ${pct(p.high, 0)} for the first team`}>
      <div className={`flex gap-0.5 ${thick ? "h-3" : "h-2"}`}>
        <div style={{ width: `${a}%` }} className={`rounded-l-sm ${p.pick === "a" ? "bg-mark" : "bg-rest"}`} />
        <div style={{ width: `${100 - a}%` }} className={`rounded-r-sm ${p.pick === "b" ? "bg-mark" : "bg-rest"}`} />
      </div>
      {thick && (
        <div className="relative mt-1.5 h-2">
          <div className="absolute top-0 h-2 border-x border-t border-dim" style={{ left: `${p.low * 100}%`, width: `${(p.high - p.low) * 100}%` }} />
        </div>
      )}
    </div>
  );
}

export function LoadState<T>({ state, what, children }: { state: Loaded<T>; what: string; children: (data: T) => React.ReactNode }) {
  if (state.data) {
    return (
      <>
        {state.error && <Banner>Could not refresh just now ({state.error}). Showing the last data received.</Banner>}
        {children(state.data)}
      </>
    );
  }
  if (state.missing) return <Panel><p className="text-soft">Could not find {what}. It may have been removed or not published yet.</p></Panel>;
  if (state.error) {
    return (
      <Panel>
        <p>Could not load {what} ({state.error}).</p>
        <button onClick={state.reload} className="mt-3 rounded border border-line bg-raised px-3 py-1.5 text-sm font-medium hover:border-dim">Try again</button>
      </Panel>
    );
  }
  return <div aria-busy="true" aria-label={`Loading ${what}`} className="grid gap-4">{[0, 1, 2].map((i) => <div key={i} className="h-36 animate-pulse rounded-lg bg-panel" />)}</div>;
}

export function Banner({ children }: { children: React.ReactNode }) {
  return <p role="status" className="mb-5 rounded border border-warn/40 bg-warn/10 px-3 py-2 text-sm text-ink">{children}</p>;
}

export function Tile({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-sm text-soft">{label}</dt>
      <dd className="font-display text-3xl font-semibold">{value}</dd>
      {detail && <dd className="text-sm text-dim">{detail}</dd>}
    </div>
  );
}

/** Wide tables scroll sideways; `wrap` lets short ones break lines instead, so they fit on a phone. */
export function Table({ head, rows, label, wrap = false }: { head: React.ReactNode[]; rows: React.ReactNode[][]; label: string; wrap?: boolean }) {
  return (
    <div className="-mx-4 overflow-x-auto px-4 sm:-mx-5 sm:px-5">
      <table aria-label={label} className={`w-full border-collapse text-sm ${wrap ? "sm:whitespace-nowrap" : "whitespace-nowrap"}`}>
        <thead>
          <tr className="border-b border-line text-left text-dim">
            {head.map((h, i) => <th key={i} scope="col" className={`py-2 pr-4 align-bottom font-medium ${i ? "text-right last:pr-0" : ""}`}>{h}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-b border-line/60 last:border-0">
              {r.map((c, j) => <td key={j} className={`py-2 pr-4 ${j ? "text-right last:pr-0" : ""}`}>{c}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Outcome({ won, label }: { won: boolean; label?: string }) {
  return (
    <span className={`inline-grid h-5 min-w-5 place-items-center rounded-sm px-1 text-xs font-semibold ${won ? "bg-mark/25 text-accent" : "bg-bad/20 text-bad"}`}>
      {label ?? (won ? "W" : "L")}
    </span>
  );
}
