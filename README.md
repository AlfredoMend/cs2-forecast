# CS2 Forecast

**Live site: https://alfredomend.github.io/cs2-forecast/**

Win probabilities for upcoming professional Counter-Strike 2 matches. The app collects the schedule and results by itself, rates the teams, predicts each match before it starts, explains the prediction, and keeps a permanent record of how it did.

No match, result or statistic is ever typed in by hand. When there is too little data about a team, the site says so and shows no prediction.

## How good is it?

Measured on 1,857 matches from October 24 to December 23, 2026 that the model had never seen:

| | Accuracy | Log loss (lower is better) | Brier score |
|---|---|---|---|
| Coin flip | 50.0% | 0.693 | 0.250 |
| Plain Elo rating | 61.9% | 0.645 | 0.227 |
| **This model** | **63.8%** | **0.635** | **0.223** |

The gain over Elo is real but small. Betting markets still predict these matches clearly better: on 2,713 matches with a market price, their log loss was 0.607 and the model's 0.623. Buying every side the model called good value would have lost about 5%, with a 95% range from -11% to +1%. Details and limits are in [docs/MODEL.md](docs/MODEL.md).

## Quick start

All commands start from the project folder. You need Python 3.12 and Node 22. No account or API key is required. On a Mac, LightGBM also needs `brew install libomp`.

```bash
python3.12 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements-dev.txt
(cd backend && .venv/bin/python -m cs2ml.cli cycle)
```

The first `cycle` creates the database, downloads the history, trains the model and predicts the coming matches. It took about two minutes on an M-series laptop. Later cycles take a few seconds.

Then start the API with its built-in update loop, and the site in a second terminal:

```bash
(cd backend && CS2_RUN_SCHEDULER=true .venv/bin/python -m uvicorn cs2ml.api:app --port 8000)
```

```bash
(cd frontend && npm ci && NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1 npm run dev)
```

The site is at http://localhost:3000.

## Commands

Run these from `backend/` with `.venv/bin/python -m cs2ml.cli`:

| Command | What it does |
|---|---|
| `cycle [--export DIR]` | One full update: schedule, results, history, retraining if due, scoring, predictions. `--export` also writes the JSON files for the static site. |
| `worker` | Runs `cycle` forever, every `CS2_REFRESH_MINUTES`. |
| `train` | Compares all models and activates the winner as a new version. |
| `history --force` | Rebuilds the merged match history from the downloaded files. |
| `record FILE` | Writes every published prediction to a CSV file. |
| `market-backtest` | Tests the model's positive expected value picks against real Polymarket prices of the last 90 days and updates the numbers on the Market page. |
| `init-db` | Creates the tables and the triggers that make predictions append-only. |

## Configuration

Copy [.env.example](.env.example) to `.env`. Every setting is optional and explained there. For PostgreSQL, set `CS2_DATABASE_URL`; the tables are created on first use. Without it the app uses a SQLite file in `data/`.

## Tests

```bash
(cd backend && .venv/bin/python -m pytest -q)
```

Set `CS2_TEST_DATABASE_URL` to an **empty** PostgreSQL database to run the database tests there as well. Its tables are dropped first.

## Layout

```
backend/cs2ml/     collection, merging, features, training, predictions, API, command line
backend/tests/     automated tests
frontend/          Next.js site, exported as static files
scripts/state.sh   keeps the database between GitHub Actions runs
.github/workflows  scheduled updates and tests
render.yaml        alternative: always-on service on Render
```

```
schedule feeds ─┐
                ├─> merged history ─> ratings and features ─> model ─> prediction snapshots ─> API or JSON files ─> site
bulk archives  ─┘                                                        (append-only)
```

## More

- [Data sources](docs/DATA_SOURCES.md): what is used, under which terms, and why HLTV is not
- [The model](docs/MODEL.md): features, leakage controls, validation, confidence, retraining
- [Deployment](docs/DEPLOYMENT.md): free hosting on GitHub, or Vercel with a live API

Predictions are estimates for information, not betting advice.
