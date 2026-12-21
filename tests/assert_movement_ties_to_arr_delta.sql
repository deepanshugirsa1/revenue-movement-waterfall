-- The waterfall identity: for every month, the classified movements must sum to
-- the change in total ARR. If a customer is double-counted or missed, this fails.
with totals as (
    select month, sum(arr_cents) as total_arr_cents
    from {{ ref('fct_arr_snapshot') }}
    group by 1
),
delta as (
    select month,
           total_arr_cents - lag(total_arr_cents) over (order by month) as arr_delta_cents
    from totals
),
moves as (
    select month, sum(movement_cents) as movement_cents
    from {{ ref('fct_arr_movement') }}
    where not is_first_month
    group by 1
)
select d.month, d.arr_delta_cents, m.movement_cents
from delta d
join moves m on m.month = d.month
where d.arr_delta_cents is not null
  and d.arr_delta_cents <> m.movement_cents
