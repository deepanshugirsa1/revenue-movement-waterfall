-- Expand each version across the months it covers: one row per customer-month.
select
    v.customer_id,
    s.month,
    v.subscription_id,
    v.plan_code,
    v.seats,
    v.term,
    v.mrr_cents
from {{ ref('stg_subscription_versions') }} v
join {{ ref('int_month_spine') }} s
  on s.month >= v.valid_from
 and s.month <  v.valid_to
