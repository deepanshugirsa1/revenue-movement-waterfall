-- Trailing twelve-month net revenue retention, derived two independent ways.
-- A: compare the same customers' ARR now against twelve months ago.
-- B: rebuild it from the movement waterfall over the same window.
-- They must agree to the cent; tests/assert_nrr_derivations_agree.sql checks it.
with base as (
    select customer_id, month, arr_cents
    from {{ ref('fct_arr_snapshot') }}
),
cohort as (
    select
        cast(b.month + interval 12 month as date) as as_of_month,
        b.customer_id,
        b.arr_cents as start_arr_cents
    from base b
    where b.arr_cents > 0
),
ending as (
    select c.as_of_month, c.customer_id, c.start_arr_cents,
           coalesce(e.arr_cents, 0) as end_arr_cents
    from cohort c
    left join base e
           on e.customer_id = c.customer_id
          and e.month = c.as_of_month
),
direct as (
    select as_of_month,
           count(*)                  as cohort_customers,
           sum(start_arr_cents)      as start_arr_cents,
           sum(end_arr_cents)        as end_arr_cents
    from ending
    group by 1
),
movements as (
    select
        e.as_of_month,
        sum(case when m.movement_type = 'expansion'    then m.movement_cents else 0 end) as expansion_cents,
        sum(case when m.movement_type = 'contraction'  then m.movement_cents else 0 end) as contraction_cents,
        sum(case when m.movement_type = 'churn'        then m.movement_cents else 0 end) as churn_cents,
        sum(case when m.movement_type = 'reactivation' then m.movement_cents else 0 end) as reactivation_cents
    from ending e
    join {{ ref('fct_arr_movement') }} m
      on m.customer_id = e.customer_id
     and m.month >  cast(e.as_of_month - interval 12 month as date)
     and m.month <= e.as_of_month
    group by 1
)
select
    d.as_of_month,
    d.cohort_customers,
    d.start_arr_cents,
    d.end_arr_cents,
    coalesce(v.expansion_cents, 0)    as expansion_cents,
    coalesce(v.contraction_cents, 0)  as contraction_cents,
    coalesce(v.churn_cents, 0)        as churn_cents,
    coalesce(v.reactivation_cents, 0) as reactivation_cents,
    d.start_arr_cents
      + coalesce(v.expansion_cents, 0) + coalesce(v.contraction_cents, 0)
      + coalesce(v.churn_cents, 0) + coalesce(v.reactivation_cents, 0)
        as end_arr_cents_from_movement,
    round(d.end_arr_cents / nullif(d.start_arr_cents, 0), 6) as nrr_direct,
    round((d.start_arr_cents
      + coalesce(v.expansion_cents, 0) + coalesce(v.contraction_cents, 0)
      + coalesce(v.churn_cents, 0) + coalesce(v.reactivation_cents, 0))
      / nullif(d.start_arr_cents, 0), 6) as nrr_from_movement
from direct d
left join movements v on v.as_of_month = d.as_of_month
where d.as_of_month <= date '2026-12-01'
