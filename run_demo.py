"""End-to-end run: generate sources, load, close a period, take the late batch,
build the models, and write artifacts/report.json with the measured numbers."""
from __future__ import annotations
import argparse, json, os, subprocess, time
import duckdb
from src import ingest

RAW = "data/raw"


def sh(cmd: list[str]) -> float:
    t0 = time.perf_counter()
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-4000:], r.stderr[-2000:])
        raise SystemExit(f"failed: {' '.join(cmd)}")
    return round(time.perf_counter() - t0, 2)


def recon_summary(con):
    rows = con.execute("""
        select variance_reason, count(*) as customer_months,
               sum(variance_cents) as variance_cents
        from fct_revenue_reconciliation group by 1 order by 2 desc
    """).fetchall()
    return {r[0]: {"customer_months": r[1], "variance_cents": r[2]} for r in rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--customers", type=int, default=60000)
    ap.add_argument("--close-through", default="2026-10-01")
    a = ap.parse_args()
    os.makedirs("artifacts", exist_ok=True)
    report = {"customers": a.customers, "close_through": a.close_through, "timings_sec": {}}

    if os.path.exists("warehouse/revenue.duckdb"):
        os.remove("warehouse/revenue.duckdb")

    report["timings_sec"]["generate"] = sh(
        ["python3", "data/generate_sources.py", "--customers", str(a.customers)])

    con = ingest.connect()
    ingest.seed_periods(con, "2024-01-01", "2026-12-01")
    t0 = time.perf_counter()
    report["subscription_versions"] = ingest.load_subscriptions(
        con, f"{RAW}/source_subscription_versions.parquet")
    report["timings_sec"]["load_subscriptions"] = round(time.perf_counter() - t0, 2)

    # Version 1 rates only: this is what was known before the close.
    con.execute(f"""create or replace temp view fx_v1 as
                    select * from read_parquet('{RAW}/source_fx_rates.parquet')
                    where rate_version = 1""")
    con.execute(f"copy (select * from fx_v1) to '{RAW}/fx_v1.parquet' (format parquet)")
    report["fx_load_v1"] = ingest.load_fx_rates(con, f"{RAW}/fx_v1.parquet", "fx-v1")

    report["load_batch_1"] = ingest.load_invoice_batch(
        con, f"{RAW}/source_invoice_lines_batch1.parquet", "batch-1")
    report["replay_batch_1"] = ingest.load_invoice_batch(
        con, f"{RAW}/source_invoice_lines_batch1.parquet", "batch-1-replay")
    con.close()

    report["timings_sec"]["dbt_build_pre_close"] = sh(["dbt", "build", "--profiles-dir", "."])
    con = ingest.connect()
    report["reconciliation_before_close"] = recon_summary(con)

    report["closed_periods"] = ingest.close_period(con, a.close_through)
    # The corrected rates arrive AFTER the close. They must not move a closed month.
    report["fx_load_v2_after_close"] = ingest.load_fx_rates(
        con, f"{RAW}/source_fx_rates.parquet", "fx-v2-late")
    report["load_batch_2_late"] = ingest.load_invoice_batch(
        con, f"{RAW}/source_invoice_lines_batch2.parquet", "batch-2-late")
    con.close()

    report["timings_sec"]["dbt_build_after_close"] = sh(["dbt", "build", "--profiles-dir", "."])

    con = ingest.connect()
    q = lambda s: con.execute(s).fetchall()
    report["reconciliation_after_close"] = recon_summary(con)
    report["row_counts"] = {
        "raw_invoice_lines": q("select count(*) from raw_invoice_lines")[0][0],
        "int_invoice_month": q("select count(*) from int_invoice_month")[0][0],
        "fct_arr_snapshot": q("select count(*) from fct_arr_snapshot")[0][0],
        "fct_arr_movement": q("select count(*) from fct_arr_movement")[0][0],
        "fct_revenue_reconciliation": q("select count(*) from fct_revenue_reconciliation")[0][0],
        "fct_region_reconciliation": q("select count(*) from fct_region_reconciliation")[0][0],
        "int_fx_effective": q("select count(*) from int_fx_effective")[0][0],
    }
    report["total_rows_modeled"] = sum(report["row_counts"].values())
    report["movement_mix"] = {
        r[0]: {"customer_months": r[1], "arr_cents": r[2]}
        for r in q("""select movement_type, count(*), sum(movement_cents)
                      from fct_arr_movement where not is_first_month group by 1""")}
    report["latest_month"] = {
        r[0].isoformat(): {"arr_dollars": round(r[1] / 100, 2), "customers": r[2]}
        for r in q("""select month, sum(arr_cents), count(*) filter (where arr_cents > 0)
                      from fct_arr_snapshot group by 1 order by 1 desc limit 1""")}
    nrr = q("""select as_of_month, cohort_customers, nrr_direct, nrr_from_movement
               from fct_nrr_cohort order by as_of_month desc limit 1""")[0]
    report["nrr_latest"] = {"as_of_month": nrr[0].isoformat(), "cohort_customers": nrr[1],
                            "nrr_direct": nrr[2], "nrr_from_movement": nrr[3],
                            "derivations_agree": nrr[2] == nrr[3]}
    ppa = q("""select count(*), sum(line_amount_cents), count(distinct original_period),
                      count(distinct target_period) from fct_prior_period_adjustment""")[0]
    report["prior_period_adjustments"] = {
        "lines": ppa[0], "amount_dollars": round((ppa[1] or 0) / 100, 2),
        "original_periods": ppa[2], "target_periods": ppa[3]}
    report["regions"] = {
        r[0]: {"customers": r[1], "currencies": r[2],
               "recognized_usd_dollars": round((r[3] or 0) / 100, 2),
               "variance_usd_cents": r[4]}
        for r in q("""select region, count(distinct customer_id),
                             count(distinct billing_currency),
                             sum(recognized_usd_cents), sum(variance_usd_cents)
                      from fct_revenue_reconciliation group by 1 order by 1""")}
    report["rollup_residual_usd_cents_max"] = q(
        "select coalesce(max(abs(rollup_residual_usd_cents)), 0) from fct_region_reconciliation")[0][0]
    report["cross_region_quarantined"] = q(
        "select count(*) from quarantine_cross_region")[0][0]
    report["lines_in_more_than_one_region"] = q("""
        select count(*) from (select invoice_line_id from raw_invoice_lines
                              group by 1 having count(distinct region) > 1)""")[0][0]
    report["fx"] = {
        "currencies": q("select count(distinct currency) from raw_fx_rates")[0][0],
        "rate_rows_loaded": q("select count(*) from raw_fx_rates")[0][0],
        "closed_months_with_a_withheld_later_rate": q("""
            select count(*) from int_fx_effective
            where is_frozen and later_versions_withheld > 0""")[0][0],
        "closed_months_using_a_post_close_rate": q("""
            select count(*) from int_fx_effective f
            join close_periods c on c.period_month = f.rate_month
            where c.status='closed'
              and f.effective_version > coalesce(c.fx_rate_version_at_close, 1)""")[0][0],
        "usd_only_variances": q("""
            select count(*) from fct_revenue_reconciliation
            where variance_cents = 0 and variance_usd_cents <> 0""")[0][0],
    }
    report["closed_period_writes"] = q("""
        select count(*) from raw_invoice_lines l
        join close_periods c on c.period_month = date_trunc('month', l.period_start)
        where c.status = 'closed' and l.exported_at > cast(c.closed_at as date)""")[0][0]
    con.close()

    offered = report["load_batch_1"]["offered"] + report["load_batch_2_late"]["offered"]
    secs = report["load_batch_1"]["seconds"] + report["load_batch_2_late"]["seconds"]
    report["ingest_rows_per_sec"] = int(offered / secs)

    with open("artifacts/report.json", "w") as f:
        json.dump(report, f, indent=2, default=str)
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
