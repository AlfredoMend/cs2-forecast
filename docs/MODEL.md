# The model

## What it does

For each match it estimates the chance that each team wins. The two numbers always add up to 100%, and swapping the teams gives exactly the mirrored result.

The model in use is a regularised logistic regression on differences between the two teams. Its inputs:

- **Strength adjusted for opponents:** ratings solved from all recent map margins, with a fast (60 days) and a slow (250 days) memory, plus Elo and Glicko-style ratings
- **Form:** last 5, 10 and 20 matches, compared with what was expected against those opponents
- **Maps:** win chance per map, weighted by how likely each map is to be played
- **Players:** estimated rating, damage, KAST, recent form and player-level Elo of the last known lineup
- **Roster:** how long the five have played together, new players
- **Context:** Valve ranking and points, rest, matches played recently, format, head to head

## No knowledge of the future

History is replayed in time order. A result counts only after the match must have ended, and lineups and player statistics only after they were published. Automated tests rewrite all later results and check that earlier features stay exactly the same.

## How the model was chosen

1. Eight walk-forward periods from April 2025 to October 2026: train on the past, predict the next period.
2. Pick the model with the lowest log loss there, provided its gain over Elo is clearly larger than chance.
3. Score the last 60 days once. That result does not influence the choice.

| Model | Validation log loss | Test log loss | Test accuracy |
|---|---|---|---|
| **Logistic regression (in use)** | **0.6180** | 0.6349 | 63.9% |
| Ensemble: regression + trees | 0.6186 | 0.6332 | 64.6% |
| CatBoost | 0.6194 | 0.6326 | 64.3% |
| Random forest | 0.6196 | 0.6343 | 64.2% |
| XGBoost | 0.6201 | 0.6334 | 64.4% |
| LightGBM | 0.6201 | 0.6332 | 64.3% |
| Elo | 0.6381 | 0.6447 | 62.4% |

On the test period the more complex models came out slightly ahead of the chosen one. The differences are far smaller than the sampling error, and switching after seeing the test would make the test meaningless, so the choice stands until the next retraining.

## Limits

- **The gain over Elo is small.** On the test it is 0.0098 in log loss, with a 95% interval from 0.0014 to 0.0181. That is about half the gain seen in validation. A likely reason is thinner map data in November 2026; the live record will show whether it was temporary.
- **The market is better.** On 2,777 matches from September 26 to December 23, 2026, log loss was 0.606 for the market and 0.624 for the model. The market sees news, lineups and vetoes that no free source publishes. Do not use this model to bet against it; the next section shows what happens.
- **Most of the signal is team strength.** Removing it costs 0.0136 in log loss. Every other group adds 0.0003 or less, and head to head and recent form add nothing measurable. They are still shown on the site because they are useful context.
- **Close calls are close to coin flips.** On the test, favorites between 55% and 65% won 56% of the time.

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
| Every pick with positive expected value | 2,213 | +22.9% | -6.4% | -12% to -1% |
| Expected value above 10% | 1,304 | +35.8% | -6.8% | -15% to +2% |
| Expected value above 20% | 803 | +49.3% | -10.0% | -20% to +1% |
| Highest expected value of each day | 89 | +110.0% | -24.8% | -60% to +16% |

Sorting by expected value mostly finds the matches where the model is most wrong. Prices from 12 hours before the start gave the same picture, and so did mixing the model with the price: the mix did not beat the price alone.

Limits of the test: Polymarket keeps detailed prices for about 90 days, the spread is assumed rather than recorded, and it ignores how little can be bought at the best price in small markets.

The live record on the same page uses the last price stored before each match started. The site itself updates only every few hours, so that price can be hours old; the prices in the ranking come live from Polymarket.
