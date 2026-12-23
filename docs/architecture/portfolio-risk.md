# Activity imports and saved stress tests

Apply migrations through 0029, [load the synthetic market](market-watchlists.md) and open **Performance**. These tools use the signed-in owner's historical USD ledger. They do not submit orders. The existing [performance and allocation calculations](analytics.md) remain available alongside the saved tests.

## Reproduce a run

1. Start a history with $200 on 5 January 2026. Save this example as UTF-8 CSV and choose it under **Import historical activity**.

```csv
reference,day,kind,symbol,quantity,amount
76e6230c-323e-4a4d-9672-92846e800a23,2026-01-05,buy,DEMOA,1,
82e61b09-ecc3-4443-875a-6d2d483010d8,2026-01-06,fee,,,5
```

2. Preview the two rows. One share costs $100 and closes at $105.25 the following day. After the fee, cash is $95 and equity is $200.25. Confirm to append both rows. Select DEMOB and check its −2.50% return.
3. Use 6 January as the new run close. Set DEMOA to −20%, loss limit to 10% and holding limit to 50%. Save the run. Loss is $21.05 and stressed equity is $179.20. Both limits are exceeded.
4. Change DEMOA to 0% and select **Compare on saved close**. The second result should equal $200.25. Download the CSV and reopen the run after adding a deposit. Its saved values stay fixed. **Save stress run** uses the current ledger revision and selected benchmark instead.

## Input contract and recovery

The browser accepts up to 32 KiB. The API accepts at most 32,768 characters and 100 rows. Keep the exact header and one stable UUID per transaction. Use observation dates in nondecreasing order from the latest ledger date. File order determines same-day processing. Buys and sells take DEMOA or DEMOB and positive units with up to four decimal places. Deposits, withdrawals, dividends and fees take a positive USD amount with up to two decimals. Fees and dividends begin after opening day.

An invalid row, duplicate reference, missing close, negative cash or oversell rejects the batch. Preview is read-only. Confirmation locks the portfolio and revalidates the complete file. Changed text, snapshot or event count requires another preview. After an interrupted confirmation check recorded transactions before retrying with the same references. Generating new UUIDs for the same transactions defeats duplicate detection.

New imports and runs verify version 3 snapshot contents and reconcile booked trade price and gross amount against the pinned close. Investigate mismatches using [market verification](market-explorer.md). Stored risk results remain accessible to authorized owners independently of later ledger changes.

## Calculation and provenance

The close-stress-v1 model replays the ledger and benchmark only through the selected UTC close. Cash equals deposits, sales and dividends less purchases, withdrawals and fees. Equity must equal cash plus the sum of closing quantities times their respective closes. Portfolio return follows the flow-adjusted daily method in the analytics guide.

Each custom shock ranges from −100% to +100%. Multiply each position value by its signed percentage change divided by 100. Add these impacts to baseline equity with cash and quantities unchanged. A loss breach means negative P&L exceeds the specified fraction of equity. Concentration compares each pre-shock holding value to total equity. Equality does not breach a limit. Limits are 0–100% and informational. Calculations use decimal amounts before display rounding. Exports repeat portfolio totals per holding. Sum position impacts only.

Migration 0026 adds model and configuration versions, risk runs, positions, custom scenarios and stress results. The linked execution record stores the frozen daily series. A model version, source snapshot, ledger revision, benchmark and scenario inputs accompany each run. No retention cleanup is scheduled. The fixture excludes live prices, sector and FX factors, derivatives, liquidity simulation and brokerage activity.

## API under /api/v1

All calls require workspace_id, active membership and the applicable owner and permission checks.

- POST /portfolios/{portfolio_id}/transactions/import accepts csv_text and returns a preview digest. Repeat with the same text and preview digest to commit. Requires market.read, portfolio-analytics.read and portfolios.transactions.write.
- POST /risk-runs accepts portfolio_id, revision, end, benchmark and scenario. The scenario contains a reference UUID, demoa, demob, loss_limit and weight_limit in percentage points. Reuse a reference only for an identical retry.
- GET /risk-runs with portfolio_id lists the latest 50 owned runs. GET /risk-runs/{run_id} returns the frozen baseline. Append /time-series for its daily points.
- POST /risk-runs/{run_id}/stress-tests accepts another scenario on the saved baseline. GET returns comparisons in creation order. Add format=csv for an audited download with portfolio-analytics.export.
- Reads require market.read, portfolio-analytics.read and risk.read. Writes additionally require risk.run. Run creation, scenario comparison, confirmed imports and exports are audited.
