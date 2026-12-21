# Revenue Movement — ARR/NRR Waterfall with a Close Cycle

Two billing sources reconciled into one ARR movement model, where every
month-over-month change is classified exactly once, the movements tie back to
the change in total ARR, NRR is derived two independent ways and cross-checked,
and recognized revenue ties to expected billing to the cent — or the build fails.

A closed month is immutable. Invoices that arrive after it carry forward as
prior-period adjustments with an audit trail, because silently restating a month
Finance has already reported is how two decks start disagreeing.

```
subscription versions (SCD2) ─┐
                              ├─► staging ─► monthly grain ─► fct_arr_snapshot
invoice lines (two batches) ──┘                              ─► fct_arr_movement
                                                             ─► fct_nrr_cohort
                                                             ─► fct_revenue_reconciliation
                                              close_periods ─► fct_prior_period_adjustment
```

## Measured run

`python run_demo.py --customers 120000`, end to end on a 2-core container:

| | |
|---|---|
| Customers / subscription versions | 120,000 / **321,559** |
| Invoice lines landed | **1,668,635** across two batches |
| Rows modeled | **14,567,357** |
| Ingest throughput | **954,648 rows/sec** |
| Replay of batch 1 | **0 inserted**, 1,615,048 recognized as already present |
| dbt build | **PASS=36, 0 errors** (8 tables, 2 views, 26 data tests) in 8.5s |
| Python unit tests | **6 passed** |
| Reconciliation after close | **every customer-month tied, variance 0 cents** |
| NRR (Dec 2026, 79,029-customer cohort) | **0.909985 both ways, agreeing exactly** |
| Late invoices after close | **2,000 lines, $1,337,821.25** carried to the open month |
| Writes into a closed period | **0** |

Full output: [`artifacts/report.json`](artifacts/report.json).

## The four invariants

1. **The waterfall ties.** For every month, the classified movements sum to the
   change in total ARR. A customer counted twice, or missed, fails the build.
2. **NRR agrees with itself.** Computed directly from cohort ARR, and rebuilt
   from the movement rows. The two must match to the cent.
3. **Revenue ties to billing.** Expected billing from the subscription record
   against recognized invoice revenue, per customer-month. A variance is allowed
   only with a documented reason; `unexplained` fails the build.
4. **Closed is closed.** Nothing lands in a closed period after close.

Definitions: [`docs/metrics.md`](docs/metrics.md) · close rules:
[`docs/close-cycle.md`](docs/close-cycle.md).

## What the sources make the pipeline survive

The generated extracts carry the defects real billing feeds carry, and the
pipeline has to handle each one correctly for the tie-out to hold:

| Defect | Handling |
|---|---|
| The same line re-exported with a later timestamp | Dedupe on `invoice_line_id`, latest export wins |
| Draft invoices in the open month | Excluded; surfaced as `not_yet_invoiced`, not as a loss |
| Voided lines reissued at the same amount | Voids excluded, reissues kept |
| Credit notes against an overcharge | Netted at the month grain |
| Mid-term seat changes on annual terms | One line per rate period, so recognition equals that month's MRR |
| A batch replayed after a close | Filtered before the close check, so no adjustment is manufactured |

Before the late batch lands, 53,391 customer-months sit in `not_yet_invoiced`
against $35.3M of draft billing. After it lands, everything ties.

## Run it

```bash
pip install -r requirements.txt
python run_demo.py --customers 60000     # generate, load, close, late batch, build, report
pytest -q pytests                        # load-path unit tests
dbt build --profiles-dir .               # rebuild and re-run all 26 data tests
```

CI runs the same sequence at 4,000 customers on every push, then fails the job
if any closed period was written to, any variance is unexplained, the two NRR
derivations disagree, or the replay was not a no-op.

## What is and is not exercised

- **The data is synthetic.** `data/generate_sources.py` is a deterministic
  generator, not a capture of a real billing system. The defect classes are
  modeled deliberately; the numbers are not anyone's revenue.
- **DuckDB is the measured engine.** `profiles.yml` carries a Snowflake target
  and the models are written to run there, but the figures above are DuckDB on
  one container, not warehouse capacity.
- **Ingest throughput is single-process** into a local file-backed database.
  It is a recorded benchmark, not a cluster number.
- **Recognition is straight-line only.** No usage-based rating, no multi-currency,
  no deferred-revenue schedule beyond the month grain, no tax.
- **ARR here is normalized MRR × 12**, not a contract-value ARR. The two differ
  for annual terms with mid-term changes, and this repo takes the MRR view
  deliberately so that the movement grain and the recognition grain match.
