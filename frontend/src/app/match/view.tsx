"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Timeline } from "@/components/charts";
import { StatusText } from "@/components/match-card";
import { Banner, Confidence, LoadState, Outcome, Panel, ProbabilityBar, Table, TeamLogo } from "@/components/ui";
import { useData, useNow } from "@/lib/api";
import { ago, cents, date, eventLine, MODEL_NAMES, num, pct, signed, split, stamp } from "@/lib/format";
import { isOpen, isThin, useLivePrices, values } from "@/lib/market";
import type { Analysis, Form as FormCount, MatchDetail, PlayerRow, Prediction, RosterMove, Side, Team, TeamBlock } from "@/lib/types";

export function MatchView() {
  const id = useSearchParams().get("id");
  const valid = id != null && /^\d+$/.test(id);
  const state = useData<MatchDetail>(valid ? `matches/${id}` : null);
  if (!valid) {
    return <Panel><p className="text-soft">This link has no match in it. <Link href="/" className="text-ink underline underline-offset-2">See all matches</Link></p></Panel>;
  }
  return <LoadState state={state} what="this match">{(m) => <Detail m={m} />}</LoadState>;
}

function Detail({ m }: { m: MatchDetail }) {
  const now = useNow();
  const p = m.prediction?.status === "ok" ? m.prediction : null;
  const x = p?.analysis;
  return (
    <div className="grid gap-5">
      <Link href="/" className="text-sm text-soft hover:text-ink">Back to matches</Link>
      <Hero m={m} p={p} now={now} />
      {p && (
        <div className="grid items-start gap-5 lg:grid-cols-2">
          <Factors m={m} p={p} />
          <Trust m={m} p={p} />
        </div>
      )}
      {p && m.market && isOpen(m, now) && <Market m={m} p={p} now={now} />}
      {x && <Comparison m={m} x={x} />}
      {x && <Maps m={m} x={x} />}
      {x && (
        <div className="grid items-start gap-5 lg:grid-cols-2">
          <Form team={m.team_a} block={x.team_a} />
          <Form team={m.team_b} block={x.team_b} />
          <Players team={m.team_a} block={x.team_a} moves={m.roster_changes.a} start={m.start} />
          <Players team={m.team_b} block={x.team_b} moves={m.roster_changes.b} start={m.start} />
        </div>
      )}
      {x && <Meetings m={m} x={x} />}
      {m.snapshots.length > 0 && <Record m={m} />}
    </div>
  );
}

function Market({ m, p, now }: { m: MatchDetail; p: Prediction; now: number }) {
  const { priceOf, failed } = useLivePrices([m]);
  const q = priceOf(m);
  const v = q && values(p.prob_a!, q);
  return (
    <Panel title="Against the market" note={<>Expected value assumes the model is right. In <Link href="/market/" className="text-ink underline underline-offset-2">a test on 90 days of real prices</Link>, picks with a positive value lost money.</>}>
      {v ? (
        <>
          <Table wrap label="Model against market price" head={["To win", "Model", "Buy price", "Breaks even at", "Expected value"]}
            rows={[v.a, v.b].map((s) => [(s.side === "a" ? m.team_a : m.team_b).name, pct(s.prob), cents(s.price), pct(s.cost), signed(s.ev)])} />
          <p className={`mt-3 text-sm ${failed ? "text-warn" : "text-soft"}`}>
            {failed ? "Live price unavailable, showing the stored one. " : ""}<a href={`https://polymarket.com/event/${m.market!.slug}`} className="underline underline-offset-2 hover:text-ink">Polymarket</a> price
            checked {ago(q!.as_of, now)}, fee included in the break-even point.{isThin(q!) ? " Thin market: little can be bought at this price." : ""}
          </p>
        </>
      ) : <p className="text-soft">This market is not taking orders right now.</p>}
    </Panel>
  );
}

function Hero({ m, p, now }: { m: MatchDetail; p: Prediction | null; now: number }) {
  const shares = p && split(p);
  const finished = m.status === "finished";
  const block = (side: Side) => {
    const team: Team = side === "a" ? m.team_a : m.team_b;
    const pick = p?.pick === side;
    return (
      <div className={`flex min-w-0 flex-1 flex-col gap-2 ${side === "b" ? "items-end text-right" : ""}`}>
        <TeamLogo team={team} size={56} />
        <h1 className="max-w-full font-display text-2xl font-semibold leading-tight [overflow-wrap:anywhere] sm:text-4xl">{team.name}</h1>
        {shares && <p className={`font-display text-4xl font-bold leading-none sm:text-6xl ${pick ? "text-accent" : "text-soft"}`}>{shares[side]}</p>}
      </div>
    );
  };
  return (
    <section className="rounded-lg border border-line bg-panel p-4 sm:p-6">
      <div className="mb-5 flex flex-wrap justify-between gap-x-6 gap-y-1 text-sm">
        <p className="text-soft">{eventLine(m)}{m.best_of ? `, best of ${m.best_of}` : ", format not announced"}{m.tier ? `, ${m.tier}-tier` : ""}</p>
        <p>
          {stamp(m.start)} {!finished && ["scheduled", "live", "postponed"].includes(m.status) && <StatusText m={m} now={now} />}
          {m.status === "cancelled" && <span className="text-warn">Cancelled</span>}
          {m.status === "unknown" && <span className="text-warn">Result not confirmed</span>}
        </p>
      </div>
      {m.rescheduled_from && <p className="mb-4 text-sm text-warn">Originally listed for {stamp(m.rescheduled_from)}.</p>}
      <div className="flex items-start justify-between gap-4">
        {block("a")}
        {m.score_a != null && <p className="self-center whitespace-nowrap font-display text-3xl font-semibold sm:text-5xl">{m.score_a}-{m.score_b}</p>}
        {block("b")}
      </div>
      {p ? (
        <div className="mt-5">
          <ProbabilityBar p={p} thick />
          <p className="mt-1 text-sm text-soft">
            Plausible range for {m.team_a.name}: {pct(p.low, 0)} to {pct(p.high, 0)}. <span className="mx-2 font-medium text-ink">{p.category}</span> <Confidence level={p.confidence!} />
          </p>
        </div>
      ) : (
        <p className="mt-5 border-t border-line pt-4 text-soft">
          {m.prediction ? `No prediction: ${m.prediction.reason}.` : "No prediction was made before this match started."} Guessing without enough evidence would be misleading, so nothing is shown.
        </p>
      )}
      {m.result && p && (
        <p className="mt-4 flex items-center gap-2 border-t border-line pt-4 text-sm">
          <Outcome won={m.result.correct} label={m.result.correct ? "Correct" : "Wrong"} />
          The last prediction before the start picked {p.pick === "a" ? m.team_a.name : m.team_b.name}.
        </p>
      )}
      {p && m.status === "scheduled" && Date.parse(m.start) > now && now - Date.parse(p.data_as_of ?? p.created_at) > 7 * 86_400_000 && (
        <div className="mt-4"><Banner>The match history behind this prediction ends {ago(p.data_as_of ?? p.created_at, now)}.</Banner></div>
      )}
    </section>
  );
}

function Factors({ m, p }: { m: MatchDetail; p: Prediction }) {
  const factors = p.factors ?? [];
  const widest = Math.max(...factors.map((f) => Math.abs(f.effect)), 0.01);
  return (
    <Panel title="Why the model leans this way" note="Percentage points each factor moves the estimate, strongest first.">
      {!factors.length && <p className="text-sm text-soft">No single factor separates these teams.</p>}
      <ul className="grid gap-4">
        {factors.map((f) => (
          <li key={f.name}>
            <div className="flex items-baseline justify-between gap-3">
              <span className="font-medium">{f.name}</span>
              <span className="whitespace-nowrap text-sm">
                {f.favors === "a" ? m.team_a.name : m.team_b.name} <span className="font-semibold">+{(Math.abs(f.effect) * 100).toFixed(1)}</span>
              </span>
            </div>
            <div className={`mt-1.5 h-1.5 rounded-sm ${f.favors === p.pick ? "bg-mark" : "bg-rest"}`} style={{ width: `${(Math.abs(f.effect) / widest) * 100}%` }} />
            <p className="mt-1.5 text-sm text-soft">{f.evidence}</p>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Trust({ m, p }: { m: MatchDetail; p: Prediction }) {
  const x = p.analysis;
  return (
    <Panel title="How solid is this estimate?">
      <p><Confidence level={p.confidence!} /></p>
      {x && x.confidence_notes.length > 0 && <ul className="mt-2 grid list-disc gap-1 pl-5 text-sm text-soft">{x.confidence_notes.map((n) => <li key={n}>{n}</li>)}</ul>}
      {x && (
        <div className="mt-5">
          <h3 className="mb-1 text-sm font-medium">Chance for {m.team_a.name} by method</h3>
          <Table label="Probability by method" head={["Method", m.team_a.name]}
            rows={[...Object.entries(x.breakdown).map(([k, v]) => [MODEL_NAMES[k] ?? k.replaceAll("_", " "), pct(v)]), [<b key="f">Final, calibrated</b>, <b key="v">{pct(p.prob_a)}</b>]]} />
        </div>
      )}
      <p className="mt-4 text-sm text-dim">Made {stamp(p.created_at)}{p.data_as_of ? `, using results up to ${stamp(p.data_as_of)}` : ""}. Model {p.model_version}.</p>
    </Panel>
  );
}

const points = (x: number) => {
  const p = Math.round(x * 100);
  return p === 0 ? "level" : `${p > 0 ? "+" : ""}${p} points`;
};

const share = (r: { n: number; wins: number } | undefined) => r && (r.n ? `${pct(r.wins / r.n, 0)} (${r.wins} of ${r.n})` : "none");
const won = (r: FormCount | undefined) => r && (r.n ? `${r.wins} of ${r.n}${r.expected == null ? "" : `, ${r.expected.toFixed(1)} expected`}` : "no matches");

/** A measure that neither team has was not recorded in that version of the prediction, and is left out. */
const MEASURES: [string, (t: TeamBlock) => React.ReactNode][] = [
  ["Opponent-adjusted rating", (t) => Math.round(t.strength)],
  ["Rating of the current five players", (t) => t.lineup?.rating ?? (t.form["30d"] && "no published lineup")],
  ["Elo rating", (t) => Math.round(t.elo)],
  ["Valve world ranking", (t) => (t.vrs_rank ? `#${t.vrs_rank}` : "unranked")],
  ["Won in the last 30 days", (t) => won(t.form["30d"])],
  ["Won in the last 90 days", (t) => won(t.form["90d"])],
  ["Last 5", (t) => share(t.form["5"])],
  ["Last 10", (t) => share(t.form["10"])],
  ["Last 20", (t) => share(t.form["20"])],
  ["Win rate, all known matches", (t) => pct(t.win_rate, 0)],
  ["Against top-30 teams", (t) => share(t.vs_top30)],
  ["Average opponent rating", (t) => Math.round(t.opponent_strength)],
  ["Last 5 against last 20, versus expectation", (t) => t.trend != null && points(t.trend)],
  ["Result swing (lower is steadier)", (t) => num(t.consistency)],
  ["Matches in 30 days", (t) => !t.form["30d"] && t.matches_30d],
  ["Last match", (t) => (t.days_idle < 1 ? "today" : `${Math.round(t.days_idle)} days ago`)],
  ["Matches on record", (t) => t.matches_known],
];

function Comparison({ m, x }: { m: MatchDetail; x: Analysis }) {
  const has = (v: React.ReactNode) => v != null && v !== false;
  const rows = MEASURES.map(([label, get]) => [label, get(x.team_a), get(x.team_b)] as const).filter(([, a, b]) => has(a) || has(b));
  return (
    <Panel title="Team comparison" note={x.team_a.form["30d"] ? "Expected wins come from the ratings before each match, so beating weak teams counts for less." : undefined}>
      <Table wrap label="Team comparison" head={["Measure", m.team_a.name, m.team_b.name]} rows={rows.map(([label, a, b]) => [<span key={label} className="text-soft">{label}</span>, a, b])} />
    </Panel>
  );
}

function Maps({ m, x }: { m: MatchDetail; x: Analysis }) {
  if (!x.maps.length) return null;
  const record = (n: number, w: number) => (n ? `${w}-${n - w}` : "none");
  return (
    <Panel title="Maps" note="The veto is not published before a match, so map choice is estimated from what each team usually plays. Records are wins and losses.">
      <Table label="Map comparison" head={["Map", "Likely played", `${m.team_a.name} wins`, `${m.team_a.name} record`, "Last 10 maps", `${m.team_b.name} record`, "Last 10 maps"]}
        rows={x.maps.map((r) => [
          <b key="m" className="font-medium">{r.map}</b>, pct(r.play, 0), pct(r.prob_a, 0), record(r.a_played, r.a_wins), record(r.a_recent_n, r.a_recent_wins),
          record(r.b_played, r.b_wins), record(r.b_recent_n, r.b_recent_wins),
        ])} />
    </Panel>
  );
}

function Form({ team, block }: { team: Team; block: TeamBlock }) {
  return (
    <Panel title={`${team.name}: recent matches`}>
      {!block.recent.length && <p className="text-sm text-soft">No recent matches on record.</p>}
      <ul className="divide-y divide-line/60 text-sm">
        {block.recent.map((r, i) => (
          <li key={i} className="flex items-center gap-3 py-2">
            <Outcome won={r.won} />
            <div className="min-w-0 flex-1">
              <p className="truncate font-medium">{r.opponent}{r.score ? ` ${r.score[0]}-${r.score[1]}` : ""}</p>
              <p className="truncate text-dim">{date(r.date)}{r.event ? `, ${r.event}` : ""}</p>
            </div>
            <span className="whitespace-nowrap text-soft" title="Win chance the ratings gave this team before that match">{pct(r.expected, 0)} expected</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Players({ team, block, moves, start }: { team: Team; block: TeamBlock; moves: RosterMove[]; start: string }) {
  const l = block.lineup;
  const age = l?.seen ? Math.round((Date.parse(start) - Date.parse(l.seen)) / 86_400_000) : null;
  const row = (r: PlayerRow) => [<b key="n" className="font-medium">{r.nick}</b>, num(r.rating), num(r.recent_rating), num(r.kd), r.adr == null ? "n/a" : r.adr.toFixed(0), r.kast == null ? "n/a" : pct(r.kast > 1 ? r.kast / 100 : r.kast, 0)];
  return (
    <Panel title={`${team.name}: players`}
      note={l ? `Last published lineup${l.seen ? `, from ${date(l.seen)}, ${age} day${age === 1 ? "" : "s"} before this match` : ""}. The lineup for this match itself is not published in advance, so a later change would be missing here.` : undefined}>
      {l ? <Table label={`${team.name} players`} head={["Player", "Rating est.", "Recent", "K/D", "ADR", "KAST"]} rows={l.players.map(row)} /> : <p className="text-sm text-soft">None of the free sources published a lineup for this team in the last 120 days. The model rates it on team results only.</p>}
      {l?.together && l.together.n > 0 && <p className="mt-3 text-sm">These five won {l.together.wins} of {l.together.n} recorded matches together, {(l.together.expected ?? 0).toFixed(1)} expected.{l.new_faces ? ` New to the lineup: ${l.new_faces}.` : ""}</p>}
      {moves.length > 0 && (
        <div className="mt-4 border-t border-line pt-3 text-sm">
          <h3 className="font-medium">Recent roster changes</h3>
          <ul className="mt-1 grid gap-1 text-soft">
            {moves.map((c) => <li key={c.date}>{date(c.date)}: {[c.in.length && `${c.in.join(", ")} in`, c.out.length && `${c.out.join(", ")} out`].filter(Boolean).join("; ")}</li>)}
          </ul>
        </div>
      )}
      {l && <p className="mt-3 text-sm text-dim">Rating is this site&apos;s own estimate from kills, deaths, damage and KAST. It is not the official HLTV rating.</p>}
    </Panel>
  );
}

function Meetings({ m, x }: { m: MatchDetail; x: Analysis }) {
  const wins = x.meetings.filter((g) => g.a_won).length;
  return (
    <Panel title="Head to head" note={x.meetings.length ? `${m.team_a.name} won ${wins} of ${x.meetings.length} recorded meetings. In testing, past meetings added almost nothing beyond team ratings.` : undefined}>
      {!x.meetings.length && <p className="text-sm text-soft">These teams have no recorded meetings.</p>}
      <ul className="divide-y divide-line/60 text-sm">
        {x.meetings.map((g, i) => (
          <li key={i} className="flex flex-wrap gap-x-4 py-2">
            <span className="w-28 text-soft">{date(g.date)}</span>
            <span className="font-medium">{g.a_won ? m.team_a.name : m.team_b.name} won</span>
            <span className="text-soft">{g.maps.map((k) => `${k.map} ${k.a}-${k.b}`).join(", ")}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function Record({ m }: { m: MatchDetail }) {
  return (
    <Panel title="Prediction record" note="Every version is stored with its time and never edited. The last one before the start is the one that gets scored.">
      <Timeline snapshots={m.snapshots} team={m.team_a.name} />
      <Table label="Prediction versions" head={["Made", m.team_a.name, "Range", "Confidence", "Reason for update"]}
        rows={[...m.snapshots].reverse().map((s) => [stamp(s.created_at), s.prob_a == null ? "No prediction" : pct(s.prob_a), s.low == null ? "" : `${pct(s.low, 0)} to ${pct(s.high, 0)}`, s.confidence ?? "", s.reason ?? s.trigger])} />
    </Panel>
  );
}
