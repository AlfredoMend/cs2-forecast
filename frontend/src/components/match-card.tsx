"use client";

import Link from "next/link";
import type { Match, Side } from "@/lib/types";
import { dayKey, eventLine, split, stamp, time, until } from "@/lib/format";
import { Confidence, ProbabilityBar, TeamLogo } from "./ui";

export function StatusText({ m, now }: { m: Match; now: number }) {
  if (m.status === "live") return <span className="font-medium text-accent">Live{m.score_a != null ? ` ${m.score_a}-${m.score_b}` : ""}</span>;
  if (m.status === "postponed") return <span className="font-medium text-warn">Delayed, no new time yet</span>;
  if (Date.parse(m.start) <= now) return <span className="text-soft">Due to start</span>;
  return <span className="text-dim">{until(m.start, now)}</span>;
}

export function MatchCard({ m, now, starred, onStar }: { m: Match; now: number; starred: Set<string>; onStar: (team: string) => void }) {
  const p = m.prediction?.status === "ok" ? m.prediction : null;
  const shares = p && split(p);
  const row = (side: Side) => {
    const team = side === "a" ? m.team_a : m.team_b;
    const pick = p?.pick === side;
    const star = starred.has(team.name);
    return (
      <div className="flex items-center gap-3">
        <TeamLogo team={team} />
        <span className={`min-w-0 flex-1 truncate text-lg font-medium ${p && !pick ? "text-soft" : ""}`}>{team.name}</span>
        <button onClick={() => onStar(team.name)} aria-pressed={star} aria-label={`${star ? "Unfollow" : "Follow"} ${team.name}`}
          className={`relative z-10 grid h-8 w-8 place-items-center rounded ${star ? "text-accent" : "text-line hover:text-soft"}`}>
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 .8l2.2 4.6 5 .7-3.6 3.5.9 5L8 12.2l-4.5 2.4.9-5L.8 6.1l5-.7z" /></svg>
        </button>
        {shares && <span className={`w-20 text-right font-display text-2xl font-semibold ${pick ? "text-accent" : "text-soft"}`}>{shares[side]}</span>}
      </div>
    );
  };
  return (
    <article className="relative flex flex-col gap-3 rounded-lg border border-line bg-panel p-4 hover:border-rest">
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <span className="font-display text-lg font-semibold">{time(m.start)}</span>
        <StatusText m={m} now={now} />
      </div>
      <p className="-mt-2 truncate text-sm text-soft">
        {eventLine(m)}{m.best_of ? `, BO${m.best_of}` : ", format not announced"}{m.tier ? `, ${m.tier}-tier` : ""}
      </p>
      {row("a")}
      {row("b")}
      {p ? (
        <>
          <ProbabilityBar p={p} />
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm">
            <span className="font-medium">{p.category}</span>
            <span className="text-soft">{p.confidence && <Confidence level={p.confidence} />}</span>
          </div>
        </>
      ) : (
        <p className="border-t border-line pt-3 text-sm text-soft">
          {m.prediction ? `No prediction: ${m.prediction.reason}` : "No prediction was made before this match started"}
        </p>
      )}
      {m.rescheduled_from && <p className="text-sm text-warn">Moved from {dayKey(m.rescheduled_from) === dayKey(m.start) ? time(m.rescheduled_from) : stamp(m.rescheduled_from)}</p>}
      <Link href={`/match/?id=${m.id}`} className="absolute inset-0 rounded-lg" aria-label={`Analysis: ${m.team_a.name} vs ${m.team_b.name}`} />
    </article>
  );
}
