# E-commerce Performance Reconciliation

Reconcile weekly order value, cash settlement, and fulfillment for an online retailer. The sample feeds are generated locally and represent fictional transactions.

The report separates settlement timing from unresolved gaps, tracks late fulfillment, and gives Finance, Operations, and Commercial a shared view of the cases they need to follow up.

## Run locally

Use Python 3.10 or later and a modern browser. Run these commands from the repository root:

```sh
python3 feeds.py work/initial
python3 report.py refresh work/initial
open work/dashboard.html
```

On other systems, open `work/dashboard.html` directly in a browser. Use the week, channel, and route filters to change the view. In the exception queue, open **View records** to inspect the source evidence for a case.

To answer an ad hoc request or advance the recurring report by one week:

```sh
python3 report.py query work/initial --start 2026-09-05 --end 2026-09-05
python3 feeds.py work/next --scenario next
python3 report.py refresh work/next
python3 -m unittest -v
```

### Cross-check settlement with spreadsheet operations

```sh
python3 report.py spreadsheet work/initial --start 2026-09-05 --end 2026-09-05
open work/spreadsheet.html
```

The spreadsheet cross-check reads the raw order and payment rows for the selected dates and compares calculated order totals with independent SQL results. Expand **Formula equivalents** to see how to look up the channel with `XLOOKUP`, sum settlement and refund events with `SUMIFS`, and produce the channel pivot from order-level results. Leave duplicate removal enabled to match SQL on all 14 orders. Disable it to see the repeated event change one order and the channel totals, then enable it to recover the match. The source CSVs stay intact.

## Sources and method

- **Orders** contains one row per order, with the order date, sales channel, fulfillment route, paid or cancelled status, order value, and approved refund.
- **Payments** contains one row per settlement or refund event. An order can settle through multiple events.
- **Shipments** contains at most one shipment per order, with the actual and promised dates. The sample policy assumes a three-day promise when a paid order has no shipment record.
- **Snapshot dates** come from the batch manifest. Dates are reporting calendar dates, and money uses whole rupiah. Generate batches in separate folders and refresh only after all files for a batch are complete.

The loader validates dates, amounts, keys, source freshness, and expected grain. It counts identical duplicate records once and displays the repeat in the exception queue. Conflicting duplicates, missing required values, or stale snapshots fail the refresh. Unmatched payment and shipment rows are shown separately. The dashboard file is replaced only after validation and rendering succeed.

SQL aggregates payment events to order grain before joining shipments, then groups the linked results by order week, channel, and route. Expected net settlement equals paid order value minus approved refunds. Observed net settlement equals matched settlements minus recorded refunds. Signed variance is observed minus expected. Gross gap adds the absolute settlement and refund differences so that opposing issues remain visible. Incomplete amounts within three calendar days are classified as pending when neither component exceeds its expected amount.

The weekly shipment rate uses completed shipments. The Shipment SLA attainment headline uses shipped plus overdue paid orders, so a missing overdue shipment is counted in its denominator. In the week of August 31, the shipped-only rate is 76 of 89, and SLA attainment is 76 of 90.

## Sample weekly operating review

For the September 13 snapshot, paid order value rose from **Rp22,677,500** to **Rp24,027,500** between the last two order weeks, while observed net settlement fell from **Rp22,093,750** to **Rp16,957,500**. The latest cohort’s **Rp6,526,875** shortfall was still within the settlement window. The earlier week had two unresolved payment cases with a combined **Rp195,625 gross gap** and **−Rp54,375 signed variance**. The ad hoc query above reproduces both values.

To investigate the settlement case, filter to week **2026-08-31**, channel **App**, and find order **O33-03**. It should have **Rp125,000** in settlement events, but the matched payment records are empty at cutoff. On the same order date, **O33-06** has a missing **Rp70,625** approved refund. These gaps move the signed total in opposite directions.

The fulfillment queue also shows **O33-07** as overdue. It appears ahead of newer, higher-value timing items. In that week, Regional shipped **32 of 45** on time and Metro shipped **44 of 44** on time. Partner cancellations increased from **1 of 28** to **3 of 28**, then **4 of 28** across the last three weeks. These segment counts provide a starting point for follow-up.

### Exception ownership and follow-up

| Owner | Decision and next check |
| --- | --- |
| Finance | Park the latest within-window shortfall. Check the settlement export for O33-03 and the refund ledger for O33-06. Close each case when the matching event posts or the source key is corrected and the variance reruns to zero. |
| Operations | Verify whether O33-07 shipped without an event or missed its promise. Compare Regional carrier scans with the shipment feed and track the next two cohorts against the 32-of-45 baseline. |
| Commercial | Keep the settlement timing window visible beside the cash metric. Break down Partner cancellations by reason on the next extract and compare the rate with the pre-increase baseline of 1 of 28. |

## Verification and limits

The clean fixture produces zero unresolved settlement orders. The seeded fixture covers split settlement, an exact duplicate, an unmatched payment and shipment, a missing settlement, a missing refund, and late or missing shipment events. Tests compare independent source-ledger totals with the dashboard rollup. They also check that a stale or malformed batch leaves the previous report byte-for-byte intact and that a valid follow-up advances the as-of date to September 20.

The data model uses one shipment per order and omits fees, chargebacks, and partial fulfillment. Historical order cohorts can change when a later snapshot contains newly posted payment or shipment events.
