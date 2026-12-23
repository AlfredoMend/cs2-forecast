"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { MatchCard } from "@/components/match-card";
import { Banner, Confidence, LoadState, Panel, TeamLogo } from "@/components/ui";
import { useData, useNow } from "@/lib/api";
import { ago, dayKey, dayLabel, eventLine, favouriteProb, split, time, zone } from "@/lib/format";
import type { Match, Slate } from "@/lib/types";

const SORTS = {
  time: "Start time",
  probability: "Win probability",
  confidence: "Model confidence",
  event: "Tournament",
  followed: "Followed teams first",
} as const;
type Sort = keyof typeof SORTS;

function useFollowed(): [Set<string>, (t: string) => void] {
  const [names, setNames] = useState<Set<string>>(new Set());
  useEffect(() => {
    try {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- browser storage is only readable after hydration
      setNames(new Set(JSON.parse(localStorage.getItem("followed") ?? "[]") as string[]));
    } catch { /* storage blocked: following simply does not persist */ }
  }, []);
  const toggle = (t: string) => {
    const next = new Set(names);
    if (!next.delete(t)) next.add(t);
    setNames(next);
    try {
      localStorage.setItem("followed", JSON.stringify([...next]));
    } catch { /* see above */ }
  };
  return [names, toggle];
}

export default function Home() {
  const state = useData<Slate>("slate");
  return (
    <LoadState state={state} what="the match slate">
      {(slate) => <Dashboard slate={slate} />}
    </LoadState>
  );
}

function Dashboard({ slate }: { slate: Slate }) {
  const now = useNow();
  const [sort, setSort] = useState<Sort>("time");
  const [day, setDay] = useState("all");
  const [followed, toggle] = useFollowed();

  const days = useMemo(() => [...new Set(slate.matches.map((m) => dayKey(m.start)))].sort(), [slate]);
  const today = slate.matches.filter((m) => dayKey(m.start) === dayKey(now));
  const shown = slate.matches.filter((m) => day === "all" || dayKey(m.start) === day);
  const isFollowed = (m: Match) => Number(followed.has(m.team_a.name) || followed.has(m.team_b.name));
  const byTime = (a: Match, b: Match) => a.start.localeCompare(b.start) || a.id - b.id;
  const order: Record<Sort, (a: Match, b: Match) => number> = {
    time: byTime,
    probability: (a, b) => favouriteProb(b) - favouriteProb(a) || byTime(a, b),
    confidence: (a, b) => (b.prediction?.confidence_score ?? -1) - (a.prediction?.confidence_score ?? -1) || byTime(a, b),
    event: (a, b) => eventLine(a).localeCompare(eventLine(b)) || byTime(a, b),
    followed: (a, b) => isFollowed(b) - isFollowed(a) || byTime(a, b),
  };
  const sorted = [...shown].sort(order[sort]);
  const groups = sort === "time" ? days.filter((d) => day === "all" || d === day).map((d) => [d, sorted.filter((m) => dayKey(m.start) === d)] as const) : [["", sorted] as const];

  const open = slate.matches.filter((m) => m.prediction?.status === "ok" && m.status === "scheduled" && Date.parse(m.start) > now);
  const openToday = open.filter((m) => dayKey(m.start) === dayKey(now));
  const clear = (list: Match[]) => list.filter((m) => m.prediction!.category !== "Near Even");
  const onlyToday = clear(openToday).length >= 3;
  const top = clear(onlyToday ? openToday : open).sort(order.probability).slice(0, 3);
  const staleHours = slate.schedule_as_of ? (now - Date.parse(slate.schedule_as_of)) / 3.6e6 : Infinity;

  return (
    <div className="grid gap-8">
      <div>
        <h1 className="font-display text-4xl font-bold leading-none sm:text-5xl">
          {today.length ? `${today.length} CS2 match${today.length === 1 ? "" : "es"} left today` : "No more CS2 matches today"}
        </h1>
        <p className="mt-2 text-soft">
          Times in {zone()}. Schedule checked {slate.schedule_as_of ? ago(slate.schedule_as_of, now) : "never"}.
        </p>
      </div>
      {staleHours > 2 && <Banner>The schedule has not been refreshed for {Math.round(staleHours)} hours. Start times and predictions may be out of date.</Banner>}

      {top.length > 0 && (
        <section aria-labelledby="top">
          <h2 id="top" className="font-display text-2xl font-semibold">{onlyToday ? "Strongest favorites today" : "Strongest upcoming favorites"}</h2>
          <ol className="mt-3 divide-y divide-line rounded-lg border border-line bg-panel">
            {top.map((m) => {
              const p = m.prediction!;
              const pick = p.pick === "a" ? m.team_a : m.team_b;
              const other = p.pick === "a" ? m.team_b : m.team_a;
              return (
                <li key={m.id} className="relative flex flex-wrap items-center gap-x-4 gap-y-1 p-4 hover:bg-raised">
                  <span className="w-24 font-display text-3xl font-bold text-accent">{split(p)[p.pick!]}</span>
                  <TeamLogo team={pick} />
                  <div className="min-w-40 flex-1">
                    <p className="text-lg font-medium leading-tight">{pick.name}</p>
                    <p className="text-sm text-soft">to beat {other.name}, {dayLabel(dayKey(m.start), now).replace(/^To/, "to")} {time(m.start)}</p>
                  </div>
                  <div className="text-sm sm:text-right">
                    <p className="font-medium">{p.category}</p>
                    <p className="text-soft"><Confidence level={p.confidence!} /></p>
                  </div>
                  <Link href={`/match/?id=${m.id}`} className="absolute inset-0" aria-label={`Analysis: ${m.team_a.name} vs ${m.team_b.name}`} />
                </li>
              );
            })}
          </ol>
        </section>
      )}

      <section aria-labelledby="all">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <h2 id="all" className="font-display text-2xl font-semibold">All upcoming matches</h2>
          <div className="flex flex-wrap gap-3 text-sm">
            <Select label="Day" value={day} onChange={setDay} options={[["all", "All days"], ...days.map((d) => [d, dayLabel(d, now)] as [string, string])]} />
            <Select label="Sort by" value={sort} onChange={(v) => setSort(v as Sort)} options={Object.entries(SORTS)} />
          </div>
        </div>
        {!slate.matches.length && <Panel className="mt-4"><p className="text-soft">The schedule feed lists no matches for the next seven days.</p></Panel>}
        {groups.map(([d, list]) => (
          <div key={d} className="mt-5">
            {d && <h3 className="mb-3 text-sm font-medium text-soft">{dayLabel(d, now)}</h3>}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {list.map((m) => <MatchCard key={m.id} m={m} now={now} starred={followed} onStar={toggle} />)}
            </div>
          </div>
        ))}
      </section>

      <p className="max-w-prose text-sm text-soft">
        The percentage is the chance of winning the match. Model confidence is separate: it says how much evidence stands behind that percentage.
        A 52% match between two well-known teams can be a high-confidence estimate, and an 80% favorite with few recorded matches a low-confidence one.
      </p>
    </div>
  );
}

function Select({ label, value, onChange, options }: { label: string; value: string; onChange: (v: string) => void; options: [string, string][] }) {
  return (
    <label className="flex items-center gap-2 text-soft">
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)} className="h-9 rounded border border-line bg-raised px-2 text-ink">
        {options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
      </select>
    </label>
  );
}
