-- The ARR waterfall. Every month-over-month change in a customer's ARR is
-- classified exactly once, so the movements for a month sum to the change in
-- total ARR for that month. That identity is asserted in tests/.
with ordered as (
    select
        customer_id,
        month,
        arr_cents,
        lag(arr_cents) over (partition by customer_id order by month) as prev_arr_cents,
        sum(case when arr_cents > 0 then 1 else 0 end) over (
            partition by customer_id order by month
            rows between unbounded preceding and 1 preceding
        ) as prior_active_months
    from {{ ref('fct_arr_snapshot') }}
)
select
    customer_id,
    month,
    coalesce(prev_arr_cents, 0) as prev_arr_cents,
    arr_cents,
    arr_cents - coalesce(prev_arr_cents, 0) as movement_cents,
    case
        when coalesce(prev_arr_cents, 0) = 0 and arr_cents > 0
             and coalesce(prior_active_months, 0) = 0 then 'new'
        when coalesce(prev_arr_cents, 0) = 0 and arr_cents > 0 then 'reactivation'
        when coalesce(prev_arr_cents, 0) > 0 and arr_cents = 0 then 'churn'
        when arr_cents > coalesce(prev_arr_cents, 0) then 'expansion'
        when arr_cents < coalesce(prev_arr_cents, 0) and arr_cents > 0 then 'contraction'
        else 'flat'
    end as movement_type,
    prev_arr_cents is null as is_first_month
from ordered
