"use client";

import Link from "next/link";
import { Banner, Confidence, LoadState, Panel, Table, TeamLogo } from "@/components/ui";
import { useData, useNow } from "@/lib/api";
import { ago, cents, date, dayKey, dayLabel, num, pct, signed, time } from "@/lib/format";
import { better, isOpen, isThin, useLivePrices, values, type Value } from "@/lib/market";
import type { BetRecord, MarketPrice, MarketRecord, Match, Slate } from "@/lib/types";

const DOCS = "https://docs.polymarket.com";

export function MarketView() {
  const slate = useData<Slate>("slate");
  const record = useData<MarketRecord>("market", 300);
  return (
    <div className="grid gap-8">
      <div>
        <h1 className="font-display text-4xl font-bold leading-none sm:text-5xl">Model vs market</h1>
        <p className="mt-2 max-w-prose text-soft">
          Where the model disagrees most with Polymarket&apos;s prices, ranked by expected value. That value is the model&apos;s own claim, so check its record first.
        </p>
      </div>
      <LoadState state={record} what="the record of past picks">{(r) => <Record r={r} />}</LoadState>
      <LoadState state={slate} what="the match slate">{(s) => <Ranking slate={s} />}</LoadState>
      <Method />
    </div>
  );
}

function Rows({ label, rows }: { label: string; rows: BetRecord[] }) {
  return (
    <Table wrap label={label} head={["If you had bought", "Picks", "Model expected", "Actual return", "95% range"]}
      rows={rows.map((x) => [x.rule, x.n.toLocaleString(), signed(x.expected),
        <span key="a" className={`font-semibold ${x.actual != null && x.actual < 0 ? "text-bad" : ""}`}>{signed(x.actual)}</span>,
        x.low == null ? "too few" : `${signed(x.low, 0)} to ${signed(x.high, 0)}`])} />
  );
}

function Record({ r }: { r: MarketRecord }) {
  const b = r.backtest;
  const all = b?.rows[0];
  const title = !all || all.actual == null ? "Record of past picks" : all.actual < 0 ? "Picks like these have lost money" : "How picks like these have done";
  return (
    <Panel title={title} note={b ? `Tested on ${b.matches.toLocaleString()} matches from ${date(`${b.from}T12:00:00`)} to ${date(`${b.to}T12:00:00`)}, using real prices just before each start and predictions made without knowing the result. Same stake on every pick, fee and spread included.` : undefined}>
      {b && <Rows label="Backtest of positive expected value picks" rows={b.rows} />}
      {b && (
        <p className="mt-4 max-w-prose text-sm text-soft">
          The market predicted these matches better than the model: log loss {num(b.market.log_loss, 3)} against {num(b.model.log_loss, 3)}, lower is better. The model
          cannot see stand-ins, vetoes or late news, so a big gap is more often the model&apos;s mistake than the market&apos;s.
        </p>
      )}
      <h3 className="mt-5 font-medium">Live record</h3>
      {r.live.matches ? (
        <>
          <p className="mt-1 text-sm text-soft">
            {r.live.matches} finished match{r.live.matches === 1 ? "" : "es"} with a published prediction and a price{r.live.since ? ` since ${date(`${r.live.since}T12:00:00`)}` : ""}.
            {r.live.matches < 300 ? " Far too few to say anything about profit." : ""}
          </p>
          <Rows label="Live record of positive expected value picks" rows={r.live.rows} />
        </>
      ) : <p className="mt-1 max-w-prose text-sm text-soft">Empty so far. It fills in as predicted matches with a stored price finish.</p>}
    </Panel>
  );
}

function Ranking({ slate }: { slate: Slate }) {
  const now = useNow();
  const listed = slate.matches.filter((m) => isOpen(m, now));
  const open = listed.filter((m) => m.prediction?.status === "ok");
  const { priceOf, failed } = useLivePrices(open);
  const priced = open.flatMap((m) => {
    const q = priceOf(m);
    return q ? [{ m, q, v: better(values(m.prediction!.prob_a!, q)) }] : [];
  }).sort((x, y) => y.v.ev - x.v.ev);
  const plus = priced.filter((x) => x.v.ev > 0);
  const rest = priced.filter((x) => x.v.ev <= 0);
  const left = listed.filter((m) => m.market || m.prediction?.status === "ok").filter((m) => !priced.some((x) => x.m.id === m.id))
    .map((m) => ({ m, why: m.prediction?.status === "ok" ? "The model has a prediction, but nobody offers a price right now" : m.prediction?.reason ?? "Not predicted yet" }));
  const oldest = priced.map((x) => x.q.as_of).sort()[0];
  return (
    <section aria-labelledby="ranking">
      <h2 id="ranking" className="font-display text-2xl font-semibold">{plus.length > 1 ? `All ${plus.length} positive picks` : "Positive picks"}, according to the model</h2>
      <p className="mt-1 text-sm text-soft">
        Every match with a positive expected value is listed, highest first. {priced.length} upcoming match{priced.length === 1 ? " has" : "es have"} both a prediction and an open market.{oldest ? ` Prices checked ${ago(oldest, now)}.` : ""}
      </p>
      {failed && oldest && <div className="mt-3"><Banner>Live prices could not be loaded. These were checked {ago(oldest, now)}, and the expected values may no longer hold.</Banner></div>}
      {plus.length > 0 ? (
        <ol className="mt-3 divide-y divide-line rounded-lg border border-line bg-panel">
          {plus.map((x) => <Pick key={x.m.id} {...x} now={now} />)}
        </ol>
      ) : (
        <Panel className="mt-3"><p className="text-soft">{priced.length ? "Right now the model sees no positive side in any match." : "No upcoming match has both a prediction and an open market."}</p></Panel>
      )}
      {rest.length > 0 && (
        <Panel className="mt-5" title="No positive side" note="After spread and fee, neither team is worth buying even if the model is right.">
          <Table wrap label="Matches without a positive side" head={["Match", "Model", "Buy price", "Best expected value"]} rows={rest.map(({ m, v }) => [
            <Link key="m" href={`/match/?id=${m.id}`} className="underline-offset-2 hover:underline">{m.team_a.name} vs {m.team_b.name}</Link>,
            `${name(m, v)} ${pct(v.prob)}`, cents(v.price), signed(v.ev)])} />
        </Panel>
      )}
      {left.length > 0 && (
        <Panel className="mt-5" title="Left out" note="Without a sound prediction or a price there is no expected value to show.">
          <ul className="divide-y divide-line/60 text-sm">
            {left.map(({ m, why }) => (
              <li key={m.id} className="flex flex-wrap justify-between gap-x-6 gap-y-1 py-2">
                <Link href={`/match/?id=${m.id}`} className="font-medium underline-offset-2 hover:underline">{m.team_a.name} vs {m.team_b.name}</Link>
                <span className="text-soft">{why}</span>
              </li>
            ))}
          </ul>
        </Panel>
      )}
    </section>
  );
}

const name = (m: Match, v: Value) => (v.side === "a" ? m.team_a : m.team_b).name;

function Pick({ m, q, v, now }: { m: Match; q: MarketPrice; v: Value; now: number }) {
  const [team, other] = v.side === "a" ? [m.team_a, m.team_b] : [m.team_b, m.team_a];
  return (
    <li className="relative flex flex-wrap items-center gap-x-4 gap-y-2 p-4 hover:bg-raised">
      <span className="w-24 font-display text-3xl font-bold">{signed(v.ev)}</span>
      <TeamLogo team={team} />
      <div className="min-w-40 flex-1">
        <p className="text-lg font-medium leading-tight">{team.name}</p>
        <p className="text-sm text-soft">to beat {other.name}, {dayLabel(dayKey(m.start), now).replace(/^To/, "to")} {time(m.start)}</p>
        {isThin(q) && <p className="text-sm text-warn">Thin market: buy at {cents(q.ask)}, sell at {cents(q.bid)} for {m.team_a.name}. Little can be bought at this price.</p>}
      </div>
      <div className="text-sm sm:text-right">
        <p>Model <span className="font-semibold">{pct(v.prob)}</span>, breaks even at <span className="font-semibold">{pct(v.cost)}</span></p>
        <p className="text-soft">Buy price {cents(v.price)} <span className="ml-2"><Confidence level={m.prediction!.confidence!} /></span></p>
      </div>
      <Link href={`/match/?id=${m.id}`} className="absolute inset-0" aria-label={`Analysis: ${m.team_a.name} vs ${m.team_b.name}`} />
    </li>
  );
}

function Method() {
  return (
    <Panel title="How it is calculated">
      <div className="grid max-w-prose gap-3 text-sm text-soft">
        <p>
          A share pays $1 if the team wins. Its cost is the current buy price plus <a href={`${DOCS}/trading/fees`} className="underline underline-offset-2 hover:text-ink">Polymarket&apos;s
          fee</a>, currently 5% × price × (1 − price). Expected value is the model&apos;s win probability divided by that cost, minus one. Prices never influence the model.
        </p>
        <p>Only match winner markets are covered. Polymarket also has markets on single maps, map totals and handicaps, but the model has not been tested on those.</p>
        <p>
          This is information about a model, not betting advice. Polymarket <a href={`${DOCS}/api-reference/geoblock`} className="underline underline-offset-2 hover:text-ink">does
          not accept new positions</a> from some countries, including the United States.
        </p>
      </div>
    </Panel>
  );
}
