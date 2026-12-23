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


## Currency

Amount columns on the sources are **minor units of the customer's billing
currency**, not cents of USD. A customer is billed in one currency, set in one
region, and list price is set locally rather than converted, which is how
subscription pricing actually works.

`rate_usd_ppm` is USD per one unit of that currency in integer micro units
(1e6). Integers, not floats: conversion is
`(amount_minor * rate_usd_ppm) // 1000000`, applied with the same rule at the
same grain on both the expected and the recognized side, so a tie in local
currency is still a tie in USD. A float rate loses the cent and the tie-out
stops meaning anything.

`int_fx_effective` decides the one rate a currency-month reports at: the
version frozen at close for a closed month, the latest version for an open one.
`assert_usd_tie_out.sql` fails the build if any customer-month ties locally but
not after conversion.

## Region

`region` is where the customer's data is produced and stored (NA, EMEA, APAC).
`fct_region_reconciliation` carries each region's own expected and recognized
totals in local currency and in USD, the global roll-up, and
`rollup_residual_usd_cents`, which must be zero.
