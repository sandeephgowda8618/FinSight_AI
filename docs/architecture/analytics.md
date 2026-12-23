# Daily analysis and personal portfolio snapshots

Apply migrations through 0029 and [load the demo](market-watchlists.md). Each operation below requires a session, active workspace membership, market.read and a workspace_id query parameter. The fixture is fictional, with 90 synthetic weekdays for DEMOA and DEMOB. DEMOC tests missing price handling.

## Watchlists and indicator inspection

Open Chart on a tracked symbol. Select a technical indicator or NONE. Apply dates sets the visible range and period. The observation selector supports keyboard access. Price overlays use USD. RSI, MACD and average volume appear separately.

GET `/api/v1/instruments/{instrument_id}/bars` accepts period from 2 to 90, default 20. Results use all preceding valid raw closes for warm-up and omit observations outside the UTC display window. Missing warm-up is represented by null. Values use decimal arithmetic and six decimal places on the wire.

- SMA and volume SMA use the trailing arithmetic mean. Volume windows require every volume.
- EMA starts at the first complete mean and uses a smoothing factor of 2 divided by the period plus one.
- Bollinger bands use two population standard deviations above and below the mean.
- RSI uses initial mean gains and losses followed by Wilder smoothing. A flat window without either is unavailable.
- MACD uses fixed 12 and 26 observation EMAs and a 9 observation signal EMA. Changing period leaves MACD unchanged.

## Analysis and instrument comparison

GET `/api/v1/instruments/compare` accepts 2–8 distinct repeated instrument_id parameters and inclusive optional start and end dates. The UI lets you select from the three demo symbols. Intersect timestamps and snapshot IDs, then divide each raw close by its first shared close and multiply by 100. The final normalized value minus 100 gives the displayed percentage change. There is no forward fill. Fewer than two shared observations return insufficient_common_data. Values exclude distributions and fees.

## Manual valuation

POST `/api/v1/portfolios` requires portfolios.write. Submit a unique name, explicit nonnegative USD cash and one or more distinct long holdings with instrument_id, positive quantity and optional nonnegative per-unit average_cost. Only instruments priced at the same current snapshot time are accepted. A missing quote rejects the entire save. This creates a new private manual portfolio with a fixed valuation. GET `/api/v1/portfolios` and GET `/api/v1/portfolios/{portfolio_id}` require portfolios.read and return only the owner's data. The application preserves the source snapshot, UTC time, currency and quantities.

Each holding contributes quantity times close. Cash plus holdings gives total equity. Weights divide market value by total equity. Unrealized profit or loss equals market value less quantity times average cost. An unknown cost leaves that position's result and aggregate result unavailable. The view does not infer transactions, realized results, cash flows, investment returns or risk metrics from a single valuation.

For the sample, two DEMOA at cost 100, one DEMOB at cost 80 and cash 11.50 result in holdings of 288.50, total equity of 300 and unrealized profit of 8.50. These are fixture checks only.

## Performance and transaction history

See [activity imports and saved stress tests](portfolio-risk.md) for CSV confirmation, frozen closing values and custom shocks.

Apply migrations through 0029. Select Performance, choose the workspace, and open a named USD history with positive cash on a demo observation date. Record historical activity in chronological order. The system always uses the pinned synthetic snapshot. It never submits orders. A history is independent of a manual valuation and cannot be inferred from one.

For a reproducible example, open with 200 USD on 5 January 2026 and record a purchase of two DEMOA units that day. At the following close the balance is 210.50 USD, the cumulative return is 5.25% and DEMOB returned −2.50%. A single return is insufficient for sample volatility. Use an earlier opening date to inspect longer periods.

All routes require workspace_id. The owner must have an active workspace membership. The read and write permissions below are resolved from workspace roles.

| Method and path | Fields and effects |
|---|---|
| POST /api/v1/portfolios | Supply name, opening_date and opening_cash. Requires portfolios.write, portfolios.transactions.write and market.read. Stores the opening deposit atomically. |
| GET /api/v1/portfolios?history=true | Lists the owner's named histories with portfolios.read. The default list still returns manual valuations. |
| POST /api/v1/portfolios/{id}/transactions | Requires portfolios.transactions.write and market.read. Supply a UUID reference, day and kind. Use quantity and symbol for buy or sell, amount for deposit, withdrawal, dividend or fee. |
| GET /api/v1/portfolios/{id}/performance | Requires portfolio-analytics.read and market.read. Optional benchmark defaults to DEMOA. DEMOB is also available. Returns daily points, summary metrics, final holdings, events and snapshot identifier. |

Replaying a transaction with the same reference and fields does not append it twice. A conflicting replay returns 409. Entries are append-only. Use observation dates, positive amounts and quantities, nonnegative cash and long holdings. The closing balance must remain positive. Opening-day fees and income are unsupported. A missing close for a held instrument or benchmark blocks the calculation. A missing source never falls back to a newer snapshot.

The calculation uses end-of-day external flows. Subtract deposits and add withdrawals to closing equity before calculating its change from the previous close. Compound daily returns from the opening balance. Purchases and sales use the day's raw USD close. Realized and unrealized results use weighted average cost. Fees and recorded dividends affect performance separately. The benchmark uses the same dates and raw closes, excluding distributions.

The series uses synthetic weekdays, including dates that may be exchange holidays. Annualized sample volatility and the Sharpe ratio use 252 periods and a zero assumed risk-free rate. Beta uses paired daily returns. Less than two returns leave volatility, Sharpe and beta unavailable. Zero volatility leaves Sharpe unavailable and a constant benchmark leaves beta unavailable. Drawdown is the percentage change from the previous high of the compounded growth series, including the opening baseline. Maximum drawdown is its most negative value. These are sample calculations, without live account synchronization, corporate actions, tax lots, VaR or expected shortfall.

## Period analysis and CSV

In Performance, select a saved history and use Period start and Period end. Values run from the opening selection's close to the end selection's close. The lifetime charts above the period controls retain the full history. The baseline includes all entries through its close. Transactions and price moves after that baseline through the final close determine the period result.

- Each holding contributes the previous closing quantity times the next price change, summed in USD. A sold holding can still contribute. Dividends and fees are separate cash items. Holding gains plus dividends less fees must equal closing equity minus starting equity minus net external flows. The API rejects a mismatch.
- Closing allocation includes cash and long positions. The fixture has one market, one equity asset class and a single USD currency. It does not provide sector metadata.
- The heatmap covers holdings during the period and the chosen benchmark. Each cell shows Pearson correlation of paired simple daily returns and the pair count. Missing prices never bridge a gap. Constant series and fewer than two pairs display a dash.
- One-day historical loss equals the negative of each cash-flow-adjusted daily return. At least 20 returns are required by this demo. VaR is the nearest-rank 95th percentile of losses. Expected shortfall averages the worst 5% by mass, using fractional weight at the boundary. Negative loss values mean gains. The 90-date sample is for demonstration only.

GET `/api/v1/portfolios/{id}/allocation` accepts optional end. GET `/api/v1/portfolios/{id}/attribution` accepts optional start, end and benchmark. Both require workspace_id and the same ownership and role checks as historical performance. Start and end must be available UTC observation dates.

POST `/api/v1/portfolios/{id}/analytics-export` uses the attribution parameters and requires its revision plus portfolio-analytics.export permission. It audits the request and returns a UTF-8 CSV attachment. A new event invalidates an earlier revision with HTTP 409. This endpoint exports the selected dashboard tables only. It does not export account data, documents or the transaction ledger. Operator review for personal data requests remains unchanged.

Each row includes snapshot, mode, currency, UTC window, benchmark, section, key, metric, value and observation count where applicable. Percentages are in percentage points. Blank cells indicate unavailable or inapplicable values. The daily series rebases to zero at the selected start.
