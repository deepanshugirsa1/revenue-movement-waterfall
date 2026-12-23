"""Land the two source extracts, enforce close-period rules, keep loads idempotent."""
from __future__ import annotations
import argparse, json, os, time
import duckdb

DB = os.environ.get("REVENUE_DB", "warehouse/revenue.duckdb")

DDL = """
create table if not exists raw_subscription_versions (
  subscription_id varchar, customer_id bigint, version_no integer,
  valid_from date, valid_to date, plan_code varchar, seats integer,
  unit_price_cents bigint, mrr_cents bigint, term varchar, status varchar,
  cohort_idx integer, region varchar, billing_currency varchar
);
create table if not exists raw_invoice_lines (
  invoice_line_id varchar, invoice_id varchar, customer_id bigint,
  subscription_id varchar, period_start date, period_end date,
  months_covered integer, line_amount_cents bigint, line_type varchar,
  invoice_status varchar, issued_at date, exported_at date,
  region varchar, billing_currency varchar, load_batch varchar
);
create table if not exists close_periods (
  period_month date primary key, status varchar, closed_at timestamp,
  fx_rate_version_at_close integer
);
create table if not exists raw_fx_rates (
  rate_month date, currency varchar, rate_version integer,
  rate_usd_ppm bigint, published_at date, load_batch varchar
);
create table if not exists quarantine_cross_region (
  invoice_line_id varchar, customer_id bigint, owning_region varchar,
  offered_region varchar, line_amount_cents bigint, billing_currency varchar,
  load_batch varchar, detected_at timestamp
);
create table if not exists prior_period_adjustments (
  invoice_line_id varchar, customer_id bigint, original_period date,
  target_period date, line_amount_cents bigint, reason varchar, load_batch varchar
);
create table if not exists restatement_log (
  logged_at timestamp, load_batch varchar, invoice_line_id varchar,
  original_period date, target_period date, action varchar
);
create table if not exists load_batches (
  load_batch varchar, source varchar, rows_offered bigint, rows_inserted bigint,
  rows_duplicate bigint, rows_deferred bigint, loaded_at timestamp
);
"""


def connect():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    con = duckdb.connect(DB)
    con.execute(DDL)
    return con


def load_subscriptions(con, path: str) -> int:
    con.execute("delete from raw_subscription_versions")
    con.execute(f"insert into raw_subscription_versions select * from read_parquet('{path}')")
    return con.execute("select count(*) from raw_subscription_versions").fetchone()[0]


def load_invoice_batch(con, path: str, batch: str) -> dict:
    """Idempotent insert. A line already loaded, or already deferred, is a no-op.
    A genuinely new line whose period is closed is deferred to a prior-period
    adjustment instead of being written back into a closed month."""
    t0 = time.perf_counter()
    con.execute(f"create or replace temp view incoming as select * from read_parquet('{path}')")
    offered = con.execute("select count(*) from incoming").fetchone()[0]

    # Residency check first. A line belongs to exactly one region: the region
    # that first landed it. The same id arriving from a second region is a
    # migration artifact, not a new event, and is quarantined rather than
    # inserted, because the amounts are identical and a row count cannot see it.
    # Ownership is decided over everything known about the line, already landed
    # and arriving in this batch, because both copies usually arrive together.
    # First delivery owns it: earliest export wins, region name breaks a tie.
    con.execute("""
        create or replace temp table owner_region as
        with all_known as (
            select invoice_line_id, region, exported_at from raw_invoice_lines
            union all
            select invoice_line_id, region, exported_at from incoming
        )
        select invoice_line_id,
               arg_min(region, (exported_at, region)) as owning_region
        from all_known group by 1
    """)
    con.execute("""
        create or replace temp table cross_region as
        select i.invoice_line_id, i.customer_id, o.owning_region,
               i.region as offered_region, i.line_amount_cents, i.billing_currency
        from incoming i
        join owner_region o on o.invoice_line_id = i.invoice_line_id
        where o.owning_region <> i.region
    """)
    cross_region = con.execute("select count(*) from cross_region").fetchone()[0]
    if cross_region:
        con.execute(f"""insert into quarantine_cross_region
                        select *, '{batch}', now() from cross_region""")

    # Anti-join first: replaying a batch must not manufacture adjustments.
    con.execute("""
        create or replace temp table incoming_new as
        select i.*, date_trunc('month', i.period_start) as period_month,
               c.status as period_status
        from incoming i
        left join close_periods c on c.period_month = date_trunc('month', i.period_start)
        where not exists (
                select 1 from raw_invoice_lines r
                where r.invoice_line_id = i.invoice_line_id
                  and r.exported_at = i.exported_at)
          and not exists (
                select 1 from prior_period_adjustments p
                where p.invoice_line_id = i.invoice_line_id)
          and not exists (
                select 1 from cross_region x
                where x.invoice_line_id = i.invoice_line_id
                  and x.offered_region = i.region)
    """)
    deferred = con.execute(
        "select count(*) from incoming_new where period_status = 'closed'").fetchone()[0]

    if deferred:
        con.execute(f"""
            insert into prior_period_adjustments
            select invoice_line_id, customer_id, period_month,
                   (select min(period_month) from close_periods
                     where status = 'open' and period_month > t.period_month),
                   line_amount_cents, 'late_arrival_after_close', '{batch}'
            from incoming_new t where period_status = 'closed'
        """)
        con.execute(f"""
            insert into restatement_log
            select now(), '{batch}', invoice_line_id, period_month,
                   (select min(period_month) from close_periods
                     where status = 'open' and period_month > t.period_month),
                   'deferred_to_open_period'
            from incoming_new t where period_status = 'closed'
        """)

    before = con.execute("select count(*) from raw_invoice_lines").fetchone()[0]
    con.execute(f"""
        insert into raw_invoice_lines
        select invoice_line_id, invoice_id, customer_id, subscription_id,
               period_start, period_end, months_covered, line_amount_cents,
               line_type, invoice_status, issued_at, exported_at,
               region, billing_currency, '{batch}'
        from incoming_new
        where coalesce(period_status, 'open') <> 'closed'
    """)
    inserted = con.execute("select count(*) from raw_invoice_lines").fetchone()[0] - before
    skipped = offered - inserted - deferred - cross_region
    con.execute("insert into load_batches values (?,?,?,?,?,?,now())",
                [batch, os.path.basename(path), offered, inserted, skipped, deferred])
    return {"batch": batch, "offered": offered, "inserted": inserted,
            "already_present_skipped": skipped, "deferred_to_adjustment": deferred,
            "quarantined_cross_region": cross_region,
            "seconds": round(time.perf_counter() - t0, 3),
            "rows_per_sec": int(offered / max(time.perf_counter() - t0, 1e-9))}


def seed_periods(con, first: str, last: str):
    con.execute("delete from close_periods")
    con.execute(f"""
        insert into close_periods
        select m::date, 'open', null, null
        from generate_series(date '{first}', date '{last}', interval 1 month) t(m)
    """)


def load_fx_rates(con, path: str, batch: str) -> dict:
    """Load dated rates. A rate for a month that is already closed cannot change
    that month: it is recorded, and a reason-coded adjustment is written instead.
    Taking the latest rate unconditionally would restate a reported quarter."""
    con.execute(f"create or replace temp view fx_in as select * from read_parquet('{path}')")
    offered = con.execute("select count(*) from fx_in").fetchone()[0]
    con.execute(f"""
        create or replace temp table fx_new as
        select f.*, c.status as period_status, c.fx_rate_version_at_close
        from fx_in f
        left join close_periods c on c.period_month = f.rate_month
        where not exists (select 1 from raw_fx_rates r
                          where r.rate_month = f.rate_month
                            and r.currency = f.currency
                            and r.rate_version = f.rate_version)
    """)
    restating = con.execute("""
        select count(*) from fx_new
        where period_status = 'closed'
          and rate_version > coalesce(fx_rate_version_at_close, 0)""").fetchone()[0]
    if restating:
        con.execute(f"""
            insert into restatement_log
            select now(), '{batch}',
                   'FX-' || currency || '-' || strftime(rate_month, '%Y%m')
                        || '-v' || rate_version,
                   rate_month,
                   (select min(period_month) from close_periods
                     where status = 'open' and period_month > t.rate_month),
                   'fx_rate_held_frozen_for_closed_period'
            from fx_new t
            where period_status = 'closed'
              and rate_version > coalesce(fx_rate_version_at_close, 0)
        """)
    con.execute(f"""insert into raw_fx_rates
                    select rate_month, currency, rate_version, rate_usd_ppm,
                           published_at, '{batch}' from fx_new""")
    return {"batch": batch, "offered": offered,
            "inserted": con.execute("select count(*) from fx_new").fetchone()[0],
            "late_versions_on_closed_periods_held": restating}


def close_period(con, period: str) -> int:
    """Close the months up to `period` and FREEZE the FX rate version each one
    is reported at. Everything downstream reads the frozen version."""
    con.execute("""
        update close_periods set status='closed', closed_at=now(),
            fx_rate_version_at_close = coalesce((
                select max(r.rate_version) from raw_fx_rates r
                where r.rate_month = close_periods.period_month), 1)
        where period_month <= ? and status='open'""", [period])
    return con.execute("select count(*) from close_periods where status='closed'").fetchone()[0]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["init", "subs", "batch", "fx", "close"])
    ap.add_argument("--path"); ap.add_argument("--batch"); ap.add_argument("--period")
    ap.add_argument("--first", default="2024-01-01"); ap.add_argument("--last", default="2026-12-01")
    a = ap.parse_args()
    con = connect()
    if a.command == "init":
        seed_periods(con, a.first, a.last); print("periods seeded")
    elif a.command == "subs":
        print(json.dumps({"subscription_versions": load_subscriptions(con, a.path)}))
    elif a.command == "batch":
        print(json.dumps(load_invoice_batch(con, a.path, a.batch)))
    elif a.command == "fx":
        print(json.dumps(load_fx_rates(con, a.path, a.batch or "fx-1")))
    elif a.command == "close":
        print(json.dumps({"closed_periods": close_period(con, a.period)}))
    con.close()
