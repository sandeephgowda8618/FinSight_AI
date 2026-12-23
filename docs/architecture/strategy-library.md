# Strategy library and scheduled paper signals

Use migrations through 0029 and the [local synthetic data](market-watchlists.md). The library in **Backtests** publishes the selected completed simulation. Unsubmitted form edits have no effect. This research workflow has no broker connection or live orders.

## Reproduce a versioned run

1. Choose DEMOA, keep all 90 observations and the 10-day average. Enter 45% for the entry budget, 5% for the stop and 3 closes for the holding limit. Keep both costs at 5 basis points.
2. Select **Test alternative windows**, enter 3,5 and set two folds. Leave the default holdout start. Run the simulation. The first selection uses 60 training closes, the second uses 75. Each tests on 15 later closes.
3. Inspect each fold, the full-period daily balances and the simulated fills. Publish the simulation with a private name. Check readiness, generate a paper signal and inspect it in Screening.
4. Change the holding limit, **Run simulation** and publish the selected run as v2. Select v1 and replay. Download the run JSON. Compare the original snapshot, settings, daily points, fills and folds. Replay generates a new run ID and retains the published strategy version.
5. Select a version ending on the final demo date. Choose an interval and update the monitor. Run the [operations worker](alerts.md#scheduling). Refresh the monitor for its latest result and review notifications in Overview. Select Paused and update to stop that version. A new version leaves previous schedules unchanged.

## Model and paper accounting

The demo-sma-v2 engine uses [next-close execution and fixture costs](backtests.md). On entry the budget is 1–100% of available cash. Divide it by the fill close including proportional fees and slippage and round down to whole shares. There is no rebalancing while invested. A zero-share order produces no fill. Daily points include close, units, remaining cash and equity. After warm-up they also include the trailing average, target and reason.

At each close after fills, a held position signals exit when the price is at or below the entry fill price times (1 − stop percentage / 100), or when its holding limit is reached. Entry counts as the first held close. Zero disables either control. The stop takes priority, followed by the holding limit, then the moving average. Exits sell all units at the next observed close. A stop cannot guarantee an exit price. Holdings are marked at the final close and the last target remains an observation. There is no persistent order book or simulated broker account.

## Walk-forward evaluation

Set validation.folds to 1–5. The default is one split. Divide the remaining N observations into consecutive blocks with boundaries at floor(i × N / folds). Each training window starts on the selected start date and ends before its test block. Earlier test blocks may enter later training sets. Rank the base and alternatives on training net return with the shorter window winning a tie. Each test starts with the original capital and empty history. All blocks must exceed the longest average. Returns are independent and are not compounded across resets.

The full chart and generated signals always use the base settings. The JSON attachment contains validation.folds with the candidate metrics, selection, dates and winner's test points and fills for each block. The top-level validation fields mirror the first split for compatibility. Inspecting the test results and repeatedly retuning the parameters introduces selection bias.

## API and ownership

Use an authenticated session with workspace_id on every path under /api/v1. Migration 0027 grants strategies.read, strategies.write and strategies.run to the standard workspace roles. An owner check protects each version and source run.

- POST /backtest-runs accepts optional allocation_pct, stop_pct and max_days with defaults 100, 0 and 0. The optional validation object includes holdout_start, alternatives and folds. Publishing requires a completed v2 run. Older results remain readable.
- POST /strategies takes name and run_id. POST /strategies/{strategy_id}/versions takes parent (latest version UUID) and run_id. A stale parent returns 409. GET /strategies lists the latest 100 versions plus older enabled monitors. It requires signals.read and strategies.read.
- POST /strategies/{strategy_id}/readiness-checks accepts version_id. POST /signals/runs accepts strategy_version_id. Both evaluate the saved snapshot. Replay sends the saved settings with strategy_version_id and a fresh reference to POST /backtest-runs. Mismatched settings return 409. An identical retry reuses the run.
- POST /strategies/{version_id}/schedule accepts enabled and minutes (0, 15, 60 or 1440). Use false and 0 to pause. Only a version ending at the latest fixture close can be enabled. Scheduled evaluations use the current snapshot with the version's original date range. A corrected snapshot can produce a new signal and private notification. No new observation is implied by a repeated scan.

The worker locks one due schedule and checks the active account, workspace, market, backtest, strategy, signal, notification, alert and schedule permissions before evaluating. The workflow and execution records retain each outcome. A data failure triggers a five-minute retry with a maximum of three attempts. An authorization failure pauses immediately. Review the source or membership and re-enable after recovery. Signals and alerts are deduplicated per version and snapshot. Reading an alert and acknowledging a signal remain separate actions.
