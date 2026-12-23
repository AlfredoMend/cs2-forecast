"use client";

import { Banner, LoadState, Panel, Table, Tile } from "@/components/ui";
import { useData, useNow } from "@/lib/api";
import { ago, date } from "@/lib/format";
import type { Status } from "@/lib/types";

const JOBS: Record<string, string> = { fixtures: "Schedule and results", history: "Match history", predict: "Predictions", train: "Model training", settle: "Scoring finished matches", cycle: "Full refresh", export: "Publishing data files" };

export function DataView() {
  const state = useData<Status>("status", 120);
  return (
    <div className="grid gap-6">
      <div>
        <h1 className="font-display text-4xl font-bold leading-none sm:text-5xl">Data sources</h1>
        <p className="mt-2 max-w-prose text-soft">Where the numbers come from and how fresh they are. HLTV is not used: it has no public API and blocks automated access.</p>
      </div>
      <LoadState state={state} what="source status">{(s) => <Body s={s} />}</LoadState>
    </div>
  );
}

function Body({ s }: { s: Status }) {
  const now = useNow();
  const old = now - Date.parse(s.generated_at) > 3 * 3.6e6;
  return (
    <>
      {(!s.healthy || old) && <Banner>Automatic updates are behind schedule. The last status report is from {ago(s.generated_at, now)}.</Banner>}
      <Panel>
        <dl className="grid grid-cols-2 gap-5 sm:grid-cols-4">
          <Tile label="Matches in history" value={s.counts.matches.toLocaleString()} />
          <Tile label="Maps" value={s.counts.maps.toLocaleString()} />
          <Tile label="Teams" value={s.counts.teams.toLocaleString()} />
          <Tile label="Players" value={s.counts.players.toLocaleString()} />
        </dl>
      </Panel>
      <div className="grid gap-4 lg:grid-cols-2">
        {s.sources.map((x) => {
          const state = x.status === "disabled" ? "Not connected" : x.status === "error" ? "Last update failed" : x.stale ? "Out of date" : "Up to date";
          const good = state === "Up to date";
          return (
            <Panel key={x.name}>
              <div className="flex items-baseline justify-between gap-3">
                <h2 className="font-display text-lg font-semibold leading-tight"><a href={x.url} className="underline-offset-2 hover:underline" rel="noreferrer">{x.title}</a></h2>
                <span className={`whitespace-nowrap text-sm font-medium ${good ? "text-accent" : state === "Not connected" ? "text-dim" : "text-warn"}`}>{state}</span>
              </div>
              <p className="mt-1 text-sm text-soft">{x.role}</p>
              <p className="mt-3 text-sm text-dim">
                {x.data_as_of ? `Data up to ${date(x.data_as_of)}. ` : ""}{x.last_checked_at ? `Checked ${ago(x.last_checked_at, now)}. ` : ""}{x.rows ? `${x.rows.toLocaleString()} rows. ` : ""}Licence: {x.licence}
              </p>
              {x.error && <p className="mt-2 text-sm text-warn [overflow-wrap:anywhere]">{x.error}</p>}
            </Panel>
          );
        })}
      </div>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Panel title="Background jobs">
          <Table label="Background jobs" head={["Job", "Last run", "Last success", "State"]}
            rows={Object.entries(s.jobs).map(([k, j]) => [JOBS[k] ?? k, ago(j.started_at, now), j.last_success_at ? ago(j.last_success_at, now) : "never", <span key="s" className={j.status === "error" ? "text-warn" : ""}>{j.status === "ok" ? "OK" : j.status}</span>])} />
        </Panel>
        <Panel title="Latest roster changes">
          {!s.roster_changes.length && <p className="text-sm text-soft">None recorded.</p>}
          <ul className="grid gap-2 text-sm">
            {s.roster_changes.map((c, i) => (
              <li key={i}><span className="font-medium">{c.team}</span> <span className="text-soft">{date(c.date)}: {[c.in.length && `${c.in.join(", ")} in`, c.out.length && `${c.out.join(", ")} out`].filter(Boolean).join("; ")}</span></li>
            ))}
          </ul>
        </Panel>
      </div>
    </>
  );
}
