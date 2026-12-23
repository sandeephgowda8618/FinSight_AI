# Private historical simulations

Apply migrations through 0029 and [load the synthetic sample](market-watchlists.md). Open Backtests, choose a workspace and select DEMOA or DEMOB, a benchmark, dates, starting USD, average window and costs. Run simulation saves a private result. Reopen it from the latest 50 runs and expand the fills or daily values to reconcile the chart. Results show saved settings even when form inputs change.

## Calculation

With default controls the demo uses up to 90 synthetic weekdays of unadjusted USD closes. All observations within the selected interval must be present for both series. Each run starts in cash and warms up inside that interval. At the close, compare the current price with the trailing simple average including that close. Above it, target a long position. Otherwise target cash. Execute changes at the following observed close, buying the maximum affordable number of whole shares or selling the entire holding. Ignore any unfilled final signal.

Both fees and slippage are charged on each fill as a fraction of traded value, with 100 basis points equal to 1%. Calculations retain fractional cents. Mark remaining shares at the last close without assuming an exit. Drawdown measures the percentage change from peak equity. Benchmark wealth starts at the same initial capital and tracks fractional buy and hold without costs. Reported returns cover the selected period.

For example, with $100, a two-day average, 60 bps fees, 40 bps slippage and closes of 10, 12, 11, 9 and 20, the second close signals entry. The third buys nine at 11 and signals exit. The fourth sells nine at 9. Costs total $1.80 and final cash is $80.20.

## API and storage

All paths use /api/v1/backtest-runs with session and workspace_id. Active workspace access, market.read and backtests.read are required. POST also requires backtests.run. Submit a fresh UUID reference per intended run. Repeat identical inputs and reference to recover the saved run_id. Conflicting reuse returns 409.

```json
{"reference":"68615300-e60b-47c6-87f1-c90266344323","symbol":"DEMOA","benchmark":"DEMOB","start":"2025-12-01","end":"2026-01-06","capital":"10000","window":10,"fee_bps":5,"slippage_bps":5}
```

GET lists recent private runs. GET /{run_id} returns the saved inputs, snapshot, strategy version, cost version, metrics, fills and points. GET /{run_id}/trades and GET /{run_id}/equity-curve return the corresponding arrays. The window spans 2–60 observations and needs another day to trade. Each cost is an integer from 0 to 500 bps.

Each run creates a cost model and either creates a strategy version or replays a published version. PostgreSQL execution_runs stores the small output arrays in output_summary alongside a linked backtest_runs record. See the [strategy library](strategy-library.md) for sizing, exits, versioning and walk-forward evaluation. Normalized trade and metric tables remain open. The fixture excludes exchange holidays as a calendar concept, corporate actions, dividends, liquidity constraints and taxes. Its fixed fictional universe cannot evaluate survivorship bias. No broker connection or real order submission.

## Compare, validate and export

Save a base run using the full demo range. Change Average days to 8, check Test alternative windows, leave 5 and 15 as alternatives and run again. The default split uses the first 60 days for training and the last 30 for evaluation on the 90-day fixture. The full-period chart always describes the base window. The validation section shows candidate scores and the selected window's separate performance on later dates.

POST to the same run endpoint with a fresh reference and an optional validation object. For a full sample ending 2026-01-06, one possible object is `{"holdout_start":"2025-12-01","alternatives":[5,15]}` with a base window of 8. Select one to five unique additional windows from 2 to 60 days. Both periods require more observations than the longest window. Training excludes the split date. Rank by unrounded training net return after costs, breaking ties in favor of the shortest window. Only the winner enters the holdout simulation, starting in cash with a new warm-up. No positions or signals cross the split. Repeatedly adjusting settings based on holdout results can bias the evaluation.

Migration 0020 already supplies strategy_variants and backtest_runs.out_of_sample_config. The saved execution includes candidate metrics, selection criteria and the winner's holdout points and fills. Existing runs without validation remain readable.

Choose Compare runs to overlay two saved base strategies. POST /compare accepts run_ids as a pair of distinct private run UUIDs. The two runs must share a snapshot and identical observation dates. The response contains both runs and difference_pp, the first net return minus the second in percentage points. The chart normalizes both starting balances to 100. Check the instrument, costs and benchmark before interpreting differences. Comparing creates no new saved record.

Download run JSON uses POST /{run_id}/exports with the same owner and workspace read checks. The attachment includes saved inputs, assumptions, IDs, metrics, chart data, fills and any validation results. Version 2 includes the simulated instrument closes in daily points. Other runs are excluded. Keep downloaded copies private. This is a research download. Operator review still applies to privacy requests.
