"use client";

import { Bars, CalibrationChart } from "@/components/charts";
import { LoadState, Panel, Table, Tile } from "@/components/ui";
import { useData } from "@/lib/api";
import { date, MODEL_NAMES, num, pct } from "@/lib/format";
import type { Bin, Metrics, Performance } from "@/lib/types";

const SLICES: Record<string, string> = { tier: "By tournament tier", format: "By format", venue: "By venue" };

export function PerformanceView() {
  const state = useData<Performance>("performance", 300);
  return (
    <div className="grid gap-8">
      <div>
        <h1 className="font-display text-4xl font-bold leading-none sm:text-5xl">Model performance</h1>
        <p className="mt-2 max-w-prose text-soft">Live results come from predictions published before each match. The backtest is the model run on past matches it had not seen in training.</p>
      </div>
      <LoadState state={state} what="performance data">{(d) => <><Live live={d.live} />{d.backtest && <Backtest b={d.backtest} />}<Versions models={d.models} /></>}</LoadState>
    </div>
  );
}

const row = (name: React.ReactNode, m: Metrics) => [name, m.n, pct(m.accuracy), num(m.log_loss, 3), num(m.brier, 3)];

function Live({ live }: { live: Performance["live"] }) {
  const o = live.overall;
  return (
    <Panel title="Live record" note={o.n ? `${o.n} settled predictions${live.since ? ` since ${date(live.since)}` : ""}.${o.n < 100 ? " Too few to judge the model yet; luck dominates below about 100 matches." : ""}` : undefined}>
      {!o.n ? (
        <p className="max-w-prose text-soft">No predicted match has finished yet. Each prediction is scored automatically once its result is in.</p>
      ) : (
        <>
          <dl className="grid grid-cols-2 gap-5 sm:grid-cols-5">
            <Tile label="Accuracy" value={pct(o.accuracy)} detail={`${o.n} matches`} />
            <Tile label="Last 7 days" value={pct(live.last_7_days.accuracy)} detail={`${live.last_7_days.n} matches`} />
            <Tile label="Last 30 days" value={pct(live.last_30_days.accuracy)} detail={`${live.last_30_days.n} matches`} />
            <Tile label="Log loss" value={num(o.log_loss, 3)} detail="Coin flip: 0.693" />
            <Tile label="Brier score" value={num(o.brier, 3)} detail="Coin flip: 0.250" />
          </dl>
          <div className="mt-6 grid gap-6 lg:grid-cols-2">
            <div>
              <h3 className="mb-1 font-medium">By category</h3>
              <Table label="Live results by category" head={["Category", "Matches", "Accuracy", "Log loss", "Brier"]} rows={live.by_category.map((c) => row(c.category, c))} />
            </div>
            {o.n >= 30 && <div><h3 className="mb-1 font-medium">Calibration</h3><CalibrationChart bins={live.calibration} /><BinTable bins={live.calibration} /></div>}
          </div>
          {live.market && (
            <p className="mt-5 max-w-prose text-sm text-soft">
              On matches with a public market price, the model&apos;s log loss is {num(live.market.model.log_loss, 3)} and the market&apos;s is {num(live.market.market.log_loss, 3)}. Lower is better.
            </p>
          )}
        </>
      )}
    </Panel>
  );
}

function BinTable({ bins }: { bins: Bin[] }) {
  return (
    <details className="mt-3 text-sm">
      <summary className="cursor-pointer text-soft hover:text-ink">Show the numbers</summary>
      <Table label="Calibration by probability range" head={["Predicted range", "Matches", "Average predicted", "Actually won"]}
        rows={bins.filter((b) => b.n).map((b) => [`${pct(b.low, 0)} to ${pct(b.high, 0)}`, b.n, pct(b.predicted), pct(b.actual)])} />
    </details>
  );
}

function Backtest({ b }: { b: NonNullable<Performance["backtest"]> }) {
  const chosen = b.candidates.find((c) => c.model === b.chosen)!;
  const t = chosen.test;
  const gap = chosen.test_vs_elo;
  const best = [...b.candidates].sort((x, y) => x.validation.log_loss! - y.validation.log_loss!);
  const elo = b.candidates.find((c) => c.model === "elo_baseline");
  return (
    <>
      <Panel title="Backtest on unseen matches"
        note={`${t.n} matches from ${date(b.windows.test_from)} to ${date(b.windows.test_to)}, scored once after the model was chosen on earlier data.`}>
        <dl className="grid grid-cols-2 gap-5 sm:grid-cols-4">
          <Tile label="Accuracy" value={pct(t.accuracy)} detail={elo ? `Elo baseline: ${pct(elo.test.accuracy)}` : undefined} />
          <Tile label="Log loss" value={num(t.log_loss, 3)} detail={elo ? `Elo baseline: ${num(elo.test.log_loss, 3)}` : undefined} />
          <Tile label="Brier score" value={num(t.brier, 3)} detail={elo ? `Elo baseline: ${num(elo.test.brier, 3)}` : undefined} />
          <Tile label="Calibration error" value={pct(t.ece)} detail="Average gap, predicted to actual" />
        </dl>
        <p className="mt-5 max-w-prose text-sm text-soft">
          Against Elo the log loss changes by {num(gap.delta, 4)} (95% interval {num(gap.low, 4)} to {num(gap.high, 4)}; negative is better).{" "}
          {gap.high < 0 ? "The gain is real but small." : "That is not a reliable difference."}
        </p>
      </Panel>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Panel title="Calibration" note="When the model says 70%, does the team win 70% of the time? Dots on the dashed line mean yes. Vertical lines show 95% sampling error.">
          <CalibrationChart bins={b.test_calibration} />
          <BinTable bins={b.test_calibration} />
        </Panel>
        <Panel title="What the model relies on" note="How much worse the forecast gets, in log loss, when a group of inputs is removed. Near zero means the group adds nothing the others don't already say.">
          <Bars label="Log loss increase when each input group is removed" rows={[...b.ablation].sort((x, y) => y.log_loss_increase - x.log_loss_increase).map((a, i) => ({
            name: a.group, value: a.log_loss_increase, label: `${a.log_loss_increase > 0 ? "+" : ""}${a.log_loss_increase.toFixed(4)}`, strong: i === 0,
          }))} />
        </Panel>
      </div>
      <Panel title="Models compared" note="The model in use was picked on validation results only. Test results were looked at afterwards and did not change the choice.">
        <Table label="Candidate models" head={["Model", "Validation log loss", "Test log loss", "Test accuracy", "Test Brier", "Test vs Elo (95% interval)"]}
          rows={best.map((c) => [
            <span key="m" className={c.model === b.chosen ? "font-semibold text-accent" : ""}>{MODEL_NAMES[c.model] ?? c.model}{c.model === b.chosen ? " (in use)" : ""}</span>,
            num(c.validation.log_loss, 4), num(c.test.log_loss, 4), pct(c.test.accuracy), num(c.test.brier, 4),
            c.model === "elo_baseline" ? "baseline" : `${num(c.test_vs_elo.delta, 4)} (${num(c.test_vs_elo.low, 4)} to ${num(c.test_vs_elo.high, 4)})`,
          ])} />
      </Panel>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Panel title="By favorite strength"><Table label="Test results by category" head={["Category", "Matches", "Accuracy", "Log loss", "Brier"]} rows={b.test_categories.map((c) => row(c.category, c))} /></Panel>
        <Panel title="By confidence level" note="From the validation period. Confidence describes the evidence, not the odds: little-known teams often meet much stronger ones, so low-confidence favorites can win more often.">
          <Table label="Validation results by confidence" head={["Confidence", "Matches", "Accuracy", "Log loss", "Average range"]}
            rows={b.confidence_levels.map((c) => [c.level, c.n, pct(c.accuracy), num(c.log_loss, 3), c.n ? `${(c.mean_range * 100).toFixed(0)} points` : ""])} />
        </Panel>
        {Object.entries(b.test_slices).map(([k, rows]) => (
          <Panel key={k} title={SLICES[k] ?? k}><Table label={SLICES[k] ?? k} head={["Group", "Matches", "Accuracy", "Log loss", "Brier"]} rows={rows.map((r) => row(r.group, r))} /></Panel>
        ))}
      </div>
    </>
  );
}

function Versions({ models }: { models: Performance["models"] }) {
  if (!models.length) return null;
  return (
    <Panel title="Model versions" note="Old versions stay on record. A retrained model takes over only if it beats guessing and is not clearly worse than plain Elo on matches it never saw.">
      <Table label="Model versions" head={["Version", "Type", "Trained", "Matches used", "Test log loss", "Live predictions scored"]}
        rows={models.map((v) => [<span key="v" className={v.active ? "font-semibold text-accent" : ""}>{v.version.split("-").slice(0, 2).join("-")}{v.active ? " (in use)" : ""}</span>,
          MODEL_NAMES[v.algorithm] ?? v.algorithm, date(v.created_at), v.n_train.toLocaleString(), num(v.test?.log_loss, 4), v.live.n])} />
    </Panel>
  );
}
