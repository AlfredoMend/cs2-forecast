# The model

## What it does

For each match it estimates the chance that each team wins. The two numbers always add up to 100%, and swapping the teams gives exactly the mirrored result.

The model in use is a regularised logistic regression on differences between the two teams. Its inputs:

- **Strength adjusted for opponents:** ratings solved from all recent map margins, with a fast (60 days) and a slow (250 days) memory, plus Elo and Glicko-style ratings
- **Form:** wins over the last 30 and 90 days, compared with what was expected against those opponents
- **Maps:** win chance per map, weighted by how likely each map is to be played
- **Players:** estimated rating, damage, KAST, recent form and player-level Elo of the last published lineup
- **Current roster:** a rating carried by the five players themselves, solved from the map margins of every match each of them played, so a transfer moves strength from one team to the other at once; also how long the five have played together and new players
- **Context:** Valve ranking and points, rest, matches played recently, format, head to head

## No knowledge of the future

History is replayed in time order. A result counts only after the match must have ended, and lineups and player statistics only after they were published. A match that only Valve lists counts from the day Valve listed it, often weeks later. Until December 23, 2026 the code assumed Valve's next monthly list instead, which was too early for one lineup in five; the numbers below are measured with the correct dates. For the time before the live results feed existed, results from the history feed count as if they had arrived on the same day, as they do now. Automated tests rewrite all later results and check that earlier features stay exactly the same.

## How the model was chosen

1. Eight walk-forward periods from April 2025 to October 2026: train on the past, predict the next period.
2. Pick the model with the lowest log loss there, provided its gain over Elo is clearly larger than chance.
3. Score the last 60 days once. That result does not influence the choice.

| Model | Validation log loss | Test log loss | Test accuracy |
|---|---|---|---|
| **Logistic regression (in use)** | **0.6199** | 0.6354 | 63.8% |
| Ensemble: regression + trees | 0.6208 | 0.6341 | 64.4% |
| XGBoost | 0.6221 | 0.6345 | 64.0% |
| CatBoost | 0.6222 | 0.6331 | 64.1% |
| LightGBM | 0.6223 | 0.6347 | 64.1% |
| Random forest | 0.6226 | 0.6340 | 63.8% |
| Elo | 0.6409 | 0.6450 | 61.9% |

On the test period the more complex models came out slightly ahead of the chosen one. The differences are far smaller than the sampling error, and switching after seeing the test would make the test meaningless, so the choice stands until the next retraining.

## Limits

- **The gain over Elo is small.** On the test it is 0.0096 in log loss, with a 95% interval from 0.0006 to 0.0181. That is about half the gain seen in validation. A likely reason is thinner map data in November 2026; the live record will show whether it was temporary.
- **The market is better.** On 2,713 matches from September 26 to December 23, 2026, log loss was 0.607 for the market and 0.623 for the model. The market sees news, lineups and vetoes that no free source publishes. Do not use this model to bet against it; the next section shows what happens.
- **Most of the signal is team strength.** Removing it costs 0.0123 in log loss. The current roster adds 0.0006, a small but real gain. Every other group adds 0.0003 or less.
- **Form adds nothing on top.** A dozen versions were tested: win rates, wins beyond expectation and map margins over 30 and 90 days, the last 5, 10 and 20 matches, and a rating with a 20-day memory. None improved predictions of unseen matches, and piling up several made them slightly worse. The likely reason is that the strength ratings already count recent matches most: a result loses half its weight in 60 days. The model keeps the two that were neutral, wins beyond expectation over 30 and 90 days.
- **Lineups arrive late or never.** No free source publishes the lineup before a match. The model uses the last published one, which is typically a month old for the less documented team, and many lower-tier teams have none.
- **Close calls are close to coin flips.** On the test, favorites between 55% and 65% won 58% of the time.

## Probability and confidence

The percentage is the chance of winning. **Confidence** says how much evidence stands behind that number, based on how far the estimate could move: how many recent matches are known, how much the answer changes with a different sample of history, whether lineups are known and new. A 52% match can have high confidence and an 80% favorite low confidence.

| Category | Favorite's chance |
|---|---|
| Very Strong Favorite | 75% or more |
| Strong Favorite | 65% to 74.9% |
| Moderate Favorite | 55% to 64.9% |
| Near Even | below 55% |

## Record keeping

Each prediction is stored with its time, model version, data cut-off and inputs. A new version is added only when something changed, such as a result, a lineup, the format or the model. Database triggers reject any change or deletion. Only the last version from before the start is scored.

## Retraining

Every seven days the whole comparison runs again. The winner takes over unless it does worse than guessing, or clearly worse than Elo, on its test period. Earlier versions and their reports stay in the database. To retrain by hand:

```bash
cd backend && .venv/bin/python -m cs2ml.cli train
```

It takes about a minute and needs roughly 800 MB of memory.

## Model against the market

The Market page ranks upcoming matches by expected value: the model's win probability divided by the cost of a share that pays $1, minus one. The cost is the current buy price plus Polymarket's taker fee, `rate × price × (1 − price)`, with a rate of 0.05 for sports when this was written. Buying the second team costs one minus the bid for the first, because both share one order book.

**That number is the model's claim, not a forecast of profit.** `python -m cs2ml.cli market-backtest` tests it on real prices from the last 90 days. The model is retrained every week on earlier matches only. Each pick is bought one cent above the last trade before the start, and the fee is included.

| If you had bought | Picks | Model expected | Actual return | 95% range |
|---|---|---|---|---|
| Every pick with positive expected value | 2,169 | +22.0% | -4.7% | -11% to +1% |
| Expected value above 10% | 1,238 | +35.3% | -6.9% | -15% to +3% |
| Expected value above 20% | 772 | +47.8% | -7.1% | -18% to +4% |
| Highest expected value of each day | 89 | +104.0% | -22.0% | -59% to +19% |

Sorting by expected value mostly finds the matches where the model is most wrong. An earlier version of the model gave the same picture with prices from 12 hours before the start, and mixing it with the price did not beat the price alone.

Limits of the test: Polymarket keeps detailed prices for about 90 days, the spread is assumed rather than recorded, and it ignores how little can be bought at the best price in small markets.

The live record on the same page uses the last price stored before each match started. The site itself updates only every few hours, so that price can be hours old; the prices in the ranking come live from Polymarket.
