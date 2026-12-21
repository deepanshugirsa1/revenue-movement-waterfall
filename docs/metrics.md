# Metric definitions

Every metric here is defined at a stated grain. Where two definitions of the same
number exist, both are computed and the build fails if they disagree.

## ARR
`arr_cents = mrr_cents * 12`, per customer per month, from the subscription
version in force on the first day of that month. Customers with no active
subscription in a month carry `0`, not a missing row — churn is only visible as
a movement if the zero exists.

## The movement waterfall
One row per customer per month in `fct_arr_movement`, classified exactly once:

| Type | Condition |
|---|---|
| `new` | ARR was zero, is now positive, and the customer has never been active |
| `reactivation` | ARR was zero, is now positive, and the customer was active before |
| `expansion` | ARR increased and was already positive |
| `contraction` | ARR decreased and is still positive |
| `churn` | ARR was positive and is now zero |
| `flat` | no change |

**Invariant.** For every month, the sum of `movement_cents` equals the change in
total ARR. `tests/assert_movement_ties_to_arr_delta.sql` fails the build otherwise.
A customer counted in two buckets, or missed entirely, cannot survive this test.

## NRR (trailing twelve months)
Cohort: customers with ARR > 0 twelve months before the as-of month. New
customers are excluded by construction — they are not in the cohort.

- **Direct:** `sum(ARR now for that cohort) / sum(ARR twelve months ago)`.
- **From the waterfall:** `(start + expansion + contraction + churn + reactivation) / start`.

Both are published on `fct_nrr_cohort`, and
`tests/assert_nrr_derivations_agree.sql` requires them to match to the cent.
Two derivations of one number is the cheapest insurance a revenue model can buy.

## Recognized revenue
Each invoice line is recognized straight-line across the months it covers. Cents
are integers: the remainder is allocated to the first month, so the recognized
months always sum back to the invoiced amount exactly. No floating point touches
money anywhere in this repo.

## Reconciliation
`fct_revenue_reconciliation` compares expected billing (from the subscription
record) with recognized revenue (from invoices), per customer-month.

- `tied` — equal to the cent.
- `not_yet_invoiced` — billing is expected in an open period but the invoice is
  still a draft. Legitimate, and it disappears when the invoice finalizes.
- `unexplained` — anything else. `tests/assert_revenue_tie_out.sql` fails the
  build if a single one exists.
