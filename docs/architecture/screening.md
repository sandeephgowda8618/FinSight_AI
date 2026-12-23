# Screening and signal history

Apply migrations through 0029 and [load the synthetic fixture](market-watchlists.md). Choose Screening and select a workspace. Start with the default nonnegative daily return. Add a close of at least 100 USD, save and run. The last close on 2026-01-06 produces one match, DEMOA at 105.25 USD. DEMOB fails the filters. DEMOC has no prices and appears separately. This sample is fixed and does not refresh from a live market.

Edit the name or conditions and save to increment the screen version. Clone creates an independent screen with a copy of the saved rules. Historical runs keep their original names, rules, version, source snapshot, observation date, ranks, missing instruments and match evidence. The latest 50 runs are available in the selector.

## Rule evaluation

Combine one to six inclusive comparisons with all or any. The available fields are the latest raw close in USD, percentage change since the previous demo weekday, volume in shares and the percentage gap between close and its five-day simple moving average including the current day. A zero volume is valid. No close means the instrument is excluded. A missing requested metric prevents an all match. An any match still succeeds when another condition passes. Decisions use decimal values before display rounding. Results sort by descending close and then symbol. Partial status indicates excluded data.

Each match produces a neutral observation with the triggering conditions and their outcomes. To evaluate a saved [base strategy](backtests.md), select a backtest and choose Evaluate strategy. The closing price on the saved end date determines the signal. A close above its trailing average gives long unless a [configured exit](strategy-library.md) takes priority. An equal or lower close gives exit. This describes the rule's target and does not require a holding or imply an executed trade. Evaluation uses the original snapshot and base window even when the run also has a holdout test. Repeating evaluation returns the original signal. Acknowledge records a status transition once. Generation time and price observation date are distinct.

## HTTP contract

Use the signed-in session and workspace_id query parameter under /api/v1. Active workspace membership, market.read, operation permissions and owner scoping apply. The standard workspace roles receive screen and signal permissions in 0021.

| Route | Inputs and behavior |
| --- | --- |
| GET /screens | List own saved screens with rules and versions |
| POST /screens | Supply name, logic and conditions. Use a distinct name to clone |
| PATCH /screens/{screen_id} | Submit all fields plus current version. Duplicate names or stale versions return 409 |
| POST /screen-runs | Supply screen_id, version and a fresh UUID reference. Requires screens.run, screens.read and signals.run. Retry with identical inputs to recover the run ID |
| GET /screen-runs and GET /screen-runs/{run_id} | List recent runs and inspect ranked results |
| POST /signals/runs | Supply strategy_version_id from a completed private demo backtest or a published paper version. Requires signals.run and backtests.read |
| GET /signals | List up to 100 recent private signals, with source IDs, observed inputs and current status |
| POST /signals/{signal_id}/acknowledge | Mark a new signal acknowledged with signals.read and signals.run |

Example screen creation body

```json
{"name":"Positive close","logic":"all","conditions":[{"metric":"return_pct","op":"gte","value":"0"},{"metric":"close","op":"gte","value":"100"}]}
```

The other metrics are volume and sma_gap_pct. Use lte for an upper bound. Unsupported fields are rejected. Screen edits preserve previous runs. A new run deliberately records fresh signals. [Screen alerts](alerts.md) add optional scheduled runs and in-app notifications. Live feeds, financial statement filters and broker orders remain unavailable.
