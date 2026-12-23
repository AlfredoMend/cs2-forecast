# Data sources

Checked on December 23, 2026. The site's Data page shows when each source was last read, how old its data is and any error.

## In use

| Source | Provides | Access and terms | Refresh |
|---|---|---|---|
| [Polymarket public API](https://docs.polymarket.com) | Schedule, start time, format, status, map scores, results since October 2025 | Documented, public, no key. The client stays far below the published rate limit. | Every cycle |
| [CS2 Professional Esports Matches](https://www.kaggle.com/datasets/ektarr/counter-strike-pro-matches) (ektarr) | Results, maps, lineups, kills, deaths, ADR and KAST since October 2023 | CC BY-SA 4.0: credit the author, and share adapted data under the same licence | Checked every 12 hours |
| [CS2 map veto data](https://www.kaggle.com/datasets/griffindesroches/comprhensive-pro-cs2-hltv-map-veto-data) (griffindesroches) | Map picks, LAN or online, map scores of best-of-three matches | MIT. Ends November 22, 2026. | Checked every 12 hours |
| [Valve Regional Standings](https://github.com/ValveSoftware/counter-strike_regional_standings) | Official ranking, points, rosters, match lists | Published by Valve on GitHub without an explicit licence | Checked every 12 hours; published about monthly |
| [PandaScore](https://developers.pandascore.co) (optional) | Second schedule and results feed, tournament tier, logos | Free plan with a token; requires the credit "Source: PandaScore" and restricts betting products | Every cycle, when a token is set |

Prices from Polymarket are used only to compare the model with the market, never as a model input. The Market page and match pages read current prices directly from Polymarket in the visitor's browser; if that fails, they show the last stored price and say how old it is.

PandaScore support is written and tested against sample responses, but not yet against the live service, because that needs a token. If you enable it, add "Source: PandaScore" to the site footer, and check first whether its limits on betting products allow the Market page.

## Looked at and not used

| Source | Reason |
|---|---|
| HLTV | No public API. Automated requests, even for `robots.txt`, get a Cloudflare block. The project does not work around that. |
| bo3.gg | `robots.txt` disallows `/api/` and signals that its content must not be used for AI training. |
| Liquipedia | The API terms rule out prediction and analysis projects. |
| GRID | CS2 data only under a commercial contract. |
| BALLDONTLIE | Matches and statistics only on a paid plan ($39.99 a month when checked). |
| Cito API | 500 free requests a month, too few for regular updates; commercial use is paid. |

## What this means for the predictions

- **No official HLTV rating, impact or entry statistics.** No free source with suitable terms has them. The player rating on the site is this project's own estimate from kills, deaths, damage and KAST, and is labelled that way.
- **Vetoes and venue are unknown before a match.** Map choice is estimated from what the teams usually play. LAN or online is used in reports only.
- **Lineups are the last published ones.** No source announces the five players of a coming match, so late stand-ins are not visible to the model.
- **Small teams have gaps.** With fewer than five recorded matches, or none in 60 days, the site gives no prediction.

## How sources are combined

Each feed is parsed into one common record. Records are merged when teams, winner, score and date agree. Different spellings of a team name are linked only on evidence: the same five players on the same day, or repeated matching results. Teams are stored in alphabetical order, because some feeds list the stronger team first and that would give away the answer. Kaggle's clock runs three hours ahead of UTC and is corrected.
