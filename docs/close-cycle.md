# The close cycle

Finance closes a month and reports it. What happens to an invoice that arrives
after that is a data-engineering decision, and silently restating a closed month
is the wrong one: the number Finance already reported stops matching the
warehouse, and nobody finds out until someone asks why two decks disagree.

## How this repo handles it

`close_periods` holds one row per month with `open` or `closed` and a
`closed_at` timestamp. On load, every incoming invoice line is tagged with its
period's status:

- **Open period** → inserted normally.
- **Closed period** → never written back. The line becomes a row in
  `prior_period_adjustments`, targeted at the first open month, with an entry in
  `restatement_log` recording where it came from and when it was deferred.

The order matters. Lines already present, or already deferred, are filtered out
*before* the close check, so replaying a batch after a close cannot manufacture
thousands of adjustments. That ordering bug is the kind that only shows up in
production, in the month after the first close.

## What the tests enforce

- `assert_closed_period_immutable` — no row may exist in a closed period with an
  export timestamp later than the close.
- `assert_every_adjustment_is_logged` — every adjustment has a log entry and a
  target period strictly after the period it came from.

## In the demo run

October 2026 and everything before it is closed. The late batch then carries
2,000 invoice lines belonging to October. None of them reaches October: all
2,000 land as prior-period adjustments against the open month, and
`closed_period_writes` in `artifacts/report.json` reads `0`.


## Closing freezes the FX rate too

A month is not only a set of invoices, it is a set of invoices *at a rate*.
When `close_period` runs it stamps `fx_rate_version_at_close` on every month it
closes, and everything downstream reads that version through
`int_fx_effective`.

A corrected rate published afterwards is loaded and kept, because the record of
what was published matters, but it does not move a closed month. The hold is
written to `restatement_log` with the action
`fx_rate_held_frozen_for_closed_period`, so the difference between what was
reported and what the corrected rate would have produced is recoverable rather
than silent.

Taking the latest rate unconditionally is the easy implementation and the wrong
one: a reported quarter changes because a rate feed updated, not because anyone
decided it should. `tests/assert_fx_rate_frozen_for_closed_periods.sql` fails
the build if a closed month ever reports at a version later than the one frozen
at close.

## Residency: a line belongs to one region

Invoices are produced and stored per region. During a regional migration the
same line is routinely emitted by two regions, with identical amounts, which
means a per-region row count cannot see it and the global roll-up quietly
double counts.

Ownership is decided over everything known about a line, already landed and
arriving in the same batch: **first delivery owns it**, earliest export wins,
region name breaks a tie. A copy offered by any other region goes to
`quarantine_cross_region` with both regions recorded, and is never inserted.

Two tests hold the line: `assert_no_cross_region_duplicate_lines.sql` (no line
id in more than one region) and `assert_region_rollup_ties.sql` (the sum of the
regions equals the global total, to the cent, in every month).
