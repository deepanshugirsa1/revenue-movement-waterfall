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
