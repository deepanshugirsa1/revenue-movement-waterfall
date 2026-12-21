-- Net revenue retention computed directly must equal the same number rebuilt
-- from the movement waterfall. Two derivations, one answer, or the build fails.
select as_of_month, end_arr_cents, end_arr_cents_from_movement
from {{ ref('fct_nrr_cohort') }}
where end_arr_cents <> end_arr_cents_from_movement
