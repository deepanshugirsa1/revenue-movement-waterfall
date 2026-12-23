# Multi-Currency ARR/NRR Waterfall with a Close Cycle

Two billing sources, three regions and seven currencies reconciled into one ARR
movement model, where every month-over-month change is classified exactly once,
the movements tie back to the change in total ARR, NRR is derived two
independent ways and cross-checked, and recognized revenue ties to expected
billing to the cent — in the billing currency *and* after conversion to USD —
or the build fails.

Money is held in minor units of the customer's billing currency and converted
at an integer rate dated to the revenue period, not to report time. A closed
month keeps the rate version it was closed at, so a corrected rate published
later cannot restate a quarter Finance has already reported.

Each region's ledger reconciles on its own and the global number is the sum of
the regions and nothing else. The same invoice line offered by a second region
is a migration artifact, not a new event: it is quarantined on arrival, because
the amounts are identical and a per-region row count cannot see it.

A closed month is immutable. Invoices that arrive after it carry forward as
prior-period adjustments with an audit trail, because silently restating a month
Finance has already reported is how two decks start disagreeing.

```
subscription versions (SCD2) ─┐
invoice lines (two batches) ──┼─► residency check ─► staging ─► monthly grain
dated FX rates (versioned) ───┘    (quarantine)        │
                                                       ├─► fct_arr_snapshot
                                                       ├─► fct_arr_movement
                                                       ├─► fct_nrr_cohort
                                                       ├─► fct_revenue_reconciliation
                                                       └─► fct_region_reconciliation
                                        close_periods ─► fct_prior_period_adjustment
                                                       └─► frozen FX version per month
```

## Measured run

`python run_demo.py --customers 120000`, end to end on a 2-core container:

| | |
|---|---|
| Customers / subscription versions | 120,000 / **321,061** |
| Regions / billing currencies | **3** (NA, EMEA, APAC) / **7** |
| Invoice lines landed | **1,672,446** across two batches |
| Rows modeled | **14,569,426** |
| Ingest throughput | **530,513 rows/sec** |
| Replay of batch 1 | **0 inserted**, 1,618,787 recognized as already present |
| dbt build | **PASS=43, 0 errors** (10 tables, 3 views, 30 data tests) in 8.8s |
| Python unit tests | **8 passed** |
| Reconciliation after close | **all 2,205,336 customer-months tied, variance 0 cents** |
| Per-region USD variance | **0 cents in all three regions** |
| Regions summed vs global roll-up | **residual 0 cents in every month** |
| Cross-region duplicates quarantined | **4,932**, and **0** lines ended up owned by two regions |
| Corrected FX rates published after close | **4 held**, **0** closed months reported at a post-close rate |
| Customer-months that tie locally but not in USD | **0** |
| NRR (Dec 2026, 79,145-customer cohort) | **0.912062 both ways, agreeing exactly** |
| Late invoices after close | **2,000 lines, $2,114,116.31** carried to the open month |
| Writes into a closed period | **0** |

Full output: [`artifacts/report.json`](artifacts/report.json).

## The eight invariants

1. **The waterfall ties.** For every month, the classified movements sum to the
   change in total ARR. A customer counted twice, or missed, fails the build.
2. **NRR agrees with itself.** Computed directly from cohort ARR, and rebuilt
   from the movement rows. The two must match to the cent.
3. **Revenue ties to billing.** Expected billing from the subscription record
   against recognized invoice revenue, per customer-month. A variance is allowed
   only with a documented reason; `unexplained` fails the build.
4. **Closed is closed.** Nothing lands in a closed period after close.
5. **The tie-out survives conversion.** Where a customer-month ties in its
   billing currency it must tie in USD: same grain, same integer rule, same
   rate version on both sides.
6. **A closed month keeps its rate.** No closed month may report at a rate
   version later than the one frozen when it closed.
7. **Regions sum to the global number.** The roll-up is the sum of the regions,
   to the cent, in every month.
8. **A line belongs to one region.** No invoice line id is owned by two
   regions; a second region's copy is quarantined, never inserted.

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
| The same line emitted by a second region | Quarantined; first delivery owns the line, earliest export wins |
| A corrected FX rate published after a close | Loaded and logged, but held: the closed month keeps its frozen version |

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
derivations disagree, the replay was not a no-op, the regions do not sum to the
global total, a line ended up owned by two regions, the residency check caught
nothing, a closed month reported at a post-close FX rate, or any customer-month
ties locally but not in USD.

## What is and is not exercised

- **The data is synthetic.** `data/generate_sources.py` is a deterministic
  generator, not a capture of a real billing system. The defect classes are
  modeled deliberately; the numbers are not anyone's revenue.
- **DuckDB is the measured engine.** `profiles.yml` carries a Snowflake target
  and the models are written to run there, but the figures above are DuckDB on
  one container, not warehouse capacity.
- **Ingest throughput is single-process** into a local file-backed database.
  It is a recorded benchmark, not a cluster number.
- **Recognition is straight-line only.** No usage-based rating, no
  deferred-revenue schedule beyond the month grain, no tax.
- **FX is a dated rate table, not a trading book.** One rate per currency-month
  with published versions. No intraday rates, no realized-versus-unrealized
  split, no hedging, no settlement-currency-versus-booking-currency distinction
  beyond the single conversion to USD.
- **Residency is a column, not an architecture.** Regions are modeled and
  reconciled; the pipeline runs in one place. The duplication and
  consistency problems are real, the physical separation is not.
- **ARR here is normalized MRR × 12**, not a contract-value ARR. The two differ
  for annual terms with mid-term changes, and this repo takes the MRR view
  deliberately so that the movement grain and the recognition grain match.
