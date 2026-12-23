"""Command line: python -m cs2ml.cli <command>"""
from __future__ import annotations

import argparse
import json
import logging

from . import db, export, ingest, jobs, market_backtest, predict, train


def main() -> None:
    p = argparse.ArgumentParser(prog="cs2ml", description="CS2 match prediction platform")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db", help="create tables and the append-only guards")
    c = sub.add_parser("cycle", help="one full update; the first run also downloads history and trains")
    c.add_argument("--export", metavar="DIR", help="also write static JSON files for the site")
    sub.add_parser("worker", help="run update cycles forever")
    sub.add_parser("train", help="validate all candidates, select, and activate a new model version")
    h = sub.add_parser("history", help="rebuild the merged match history")
    h.add_argument("--force", action="store_true")
    sub.add_parser("predict", help="refresh predictions from data already stored")
    e = sub.add_parser("export", help="write static JSON files")
    e.add_argument("dir")
    r = sub.add_parser("record", help="write every published prediction to a CSV file")
    r.add_argument("file")
    sub.add_parser("market-backtest", help="test the model's positive-value picks against real past prices (takes a few minutes)")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    db.get_engine()
    if a.cmd == "worker":
        return jobs.forever()
    out = {"init-db": lambda: "database ready", "cycle": lambda: jobs.cycle(getattr(a, "export", None)),
           "train": lambda: jobs.run("train", train.train, 1), "history": lambda: jobs.run("history", lambda: ingest.refresh_history(force=a.force)),
           "predict": lambda: [jobs.run("settle", predict.settle), jobs.run("predict", predict.run_predictions)],
           "market-backtest": market_backtest.run, "record": lambda: export.record(a.file), "export": lambda: jobs.run("export", lambda: export.write(a.dir))}[a.cmd]()
    print(json.dumps(out, indent=2, default=str))
    failed = out is None or (isinstance(out, dict) and "skipped" not in out and a.cmd == "cycle" and out.get("predict") is None)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
