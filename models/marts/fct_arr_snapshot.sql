-- ARR for every customer in every month, zero when they are not subscribed.
-- The dense grid is what makes churn and reactivation visible as movements.
with customers as (
    select customer_id,
           max(region) as region,
           max(billing_currency) as billing_currency
    from {{ ref('int_subscription_month') }}
    group by 1
),
grid as (
    select c.customer_id, c.region, c.billing_currency, s.month
    from customers c
    cross join {{ ref('int_month_spine') }} s
)
select
    g.customer_id,
    g.month,
    g.region,
    g.billing_currency,
    coalesce(m.mrr_cents, 0)             as mrr_cents,
    coalesce(m.mrr_cents, 0) * 12        as arr_cents,
    coalesce(m.mrr_usd_cents, 0)         as mrr_usd_cents,
    coalesce(m.mrr_usd_cents, 0) * 12    as arr_usd_cents,
    m.fx_version,
    m.plan_code,
    m.seats
from grid g
left join {{ ref('int_subscription_month') }} m
       on m.customer_id = g.customer_id
      and m.month = g.month
