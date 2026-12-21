-- Expected billing from the subscription record against revenue recognized from
-- invoices, per customer-month. Every non-zero variance must carry a reason;
-- tests/assert_revenue_tie_out.sql fails the build if any is unexplained.
with expected as (
    select customer_id, month, sum(mrr_cents) as expected_cents
    from {{ ref('int_subscription_month') }}
    group by 1, 2
),
recognized as (
    select customer_id, month, sum(recognized_cents) as recognized_cents
    from {{ ref('int_invoice_month') }}
    group by 1, 2
),
open_months as (
    select min(period_month) as first_open_month
    from {{ source('raw', 'close_periods') }}
    where status = 'open'
),
joined as (
    select
        coalesce(e.customer_id, r.customer_id) as customer_id,
        coalesce(e.month, r.month)             as month,
        coalesce(e.expected_cents, 0)          as expected_cents,
        coalesce(r.recognized_cents, 0)        as recognized_cents
    from expected e
    full outer join recognized r
      on r.customer_id = e.customer_id and r.month = e.month
)
select
    j.customer_id,
    j.month,
    j.expected_cents,
    j.recognized_cents,
    j.recognized_cents - j.expected_cents as variance_cents,
    case
        when j.recognized_cents = j.expected_cents then 'tied'
        when j.recognized_cents = 0 and j.expected_cents > 0
             and j.month >= o.first_open_month then 'not_yet_invoiced'
        else 'unexplained'
    end as variance_reason
from joined j
cross join open_months o
