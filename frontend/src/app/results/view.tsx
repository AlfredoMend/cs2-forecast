"use client";

import Link from "next/link";
import { useState } from "react";
import { LoadState, Outcome, Panel, Table } from "@/components/ui";
import { useData } from "@/lib/api";
import { date, pct, stamp } from "@/lib/format";
import type { History, Match } from "@/lib/types";

const TABS = [["live", "Our predictions"], ["recent", "All recent results"], ["backtest", "Backtest"]] as const;
type Tab = (typeof TABS)[number][0];

export function ResultsView() {
  const state = useData<History>("history", 300);
  const [tab, setTab] = useState<Tab>("live");
  return (
    <div className="grid gap-6">
      <div>
        <h1 className="font-display text-4xl font-bold leading-none sm:text-5xl">Results</h1>
        <p className="mt-2 max-w-prose text-soft">Published predictions next to what happened. Predictions are locked once made and cannot be edited later.</p>
      </div>
      <div className="flex flex-wrap gap-2">
        {TABS.map(([k, label]) => (
          <button key={k} aria-pressed={tab === k} onClick={() => setTab(k)}
            className={`h-9 rounded border px-3 text-sm font-medium ${tab === k ? "border-mark bg-mark/15 text-ink" : "border-line bg-panel text-soft hover:text-ink"}`}>{label}</button>
        ))}
      </div>
      <LoadState state={state} what="results">{(h) => (tab === "live" ? <Live h={h} /> : tab === "recent" ? <Recent h={h} /> : <Backtest h={h} />)}</LoadState>
    </div>
  );
}

const score = (m: Match) =>
  m.status === "cancelled" ? "Cancelled" : m.status === "unknown" ? "Not confirmed" : m.score_a != null ? `${m.score_a}-${m.score_b}` : m.winner ? `${m.winner === "a" ? m.team_a.name : m.team_b.name} won` : "n/a";
const link = (m: Match) => <Link href={`/match/?id=${m.id}`} className="font-medium underline-offset-2 hover:underline">{m.team_a.name} vs {m.team_b.name}</Link>;
const call = (m: Match) => {
  const p = m.prediction;
  if (p?.status !== "ok") return <span className="text-dim">none</span>;
  return `${p.pick === "a" ? m.team_a.name : m.team_b.name} ${pct(Math.max(p.prob_a!, p.prob_b!))}`;
};

function Live({ h }: { h: History }) {
  if (!h.predictions.length) {
    return <Panel><p className="max-w-prose text-soft">No predicted match has finished yet. Predictions appear here, right or wrong, as soon as results come in. Until then, the Backtest tab shows how the model did on past matches.</p></Panel>;
  }
  return (
    <Panel>
      <Table label="Predictions and results" head={["Match", "Start", "Prediction", "Score", "Outcome"]}
        rows={h.predictions.map((m) => [link(m), stamp(m.start), call(m), score(m), <Outcome key="o" won={m.correct} label={m.correct ? "Correct" : "Wrong"} />])} />
    </Panel>
  );
}

function Recent({ h }: { h: History }) {
  return (
    <Panel note="Every match from the schedule feed in the last seven days, including ones that finished before this site made predictions.">
      <Table label="Recent results" head={["Match", "Start", "Score", "Prediction"]} rows={h.recent_results.map((m) => [link(m), stamp(m.start), score(m), call(m)])} />
    </Panel>
  );
}

function Backtest({ h }: { h: History }) {
  const [shown, setShown] = useState(50);
  return (
    <Panel note="These are not live predictions. They show what the model would have said about past matches it was not trained on.">
      <Table label="Backtest matches" head={["Match", "Date", "Model favorite", "Winner", "Outcome"]}
        rows={h.backtest.slice(0, shown).map((r) => {
          const pickA = r.prob_a >= 0.5;
          const right = pickA === (r.winner === 0);
          return [<b key="m" className="font-medium">{r.team_a} vs {r.team_b}</b>, date(r.start), `${pickA ? r.team_a : r.team_b} ${pct(Math.max(r.prob_a, 1 - r.prob_a))}`,
            r.winner === 0 ? r.team_a : r.team_b, <Outcome key="o" won={right} label={right ? "Correct" : "Wrong"} />];
        })} />
      {shown < h.backtest.length && <button onClick={() => setShown(shown + 100)} className="mt-4 h-9 rounded border border-line bg-raised px-3 text-sm font-medium hover:border-dim">Show more</button>}
    </Panel>
  );
}
