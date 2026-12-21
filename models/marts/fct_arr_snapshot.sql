-- ARR for every customer in every month, zero when they are not subscribed.
-- The dense grid is what makes churn and reactivation visible as movements.
with customers as (
    select distinct customer_id from {{ ref('int_subscription_month') }}
),
grid as (
    select c.customer_id, s.month
    from customers c
    cross join {{ ref('int_month_spine') }} s
)
select
    g.customer_id,
    g.month,
    coalesce(m.mrr_cents, 0)        as mrr_cents,
    coalesce(m.mrr_cents, 0) * 12   as arr_cents,
    m.plan_code,
    m.seats
from grid g
left join {{ ref('int_subscription_month') }} m
       on m.customer_id = g.customer_id
      and m.month = g.month
