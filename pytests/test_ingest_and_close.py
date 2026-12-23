"""Unit tests for the load path: idempotency, and close-period routing.

The model-level invariants (waterfall identity, NRR cross-check, penny tie-out,
closed-period immutability) are asserted by the dbt tests in tests/, which the
CI workflow runs on every push.
"""
import os, sys
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture()
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("REVENUE_DB", str(tmp_path / "t.duckdb"))
    import importlib
    from src import ingest as ing
    importlib.reload(ing)
    c = ing.connect()
    ing.seed_periods(c, "2026-01-01", "2026-03-01")
    yield c, ing, tmp_path
    c.close()


def write_lines(tmp_path, name, rows):
    df = pd.DataFrame(rows)
    df["period_start"] = pd.to_datetime(df["period_start"])
    df["period_end"] = pd.to_datetime(df["period_end"])
    df["issued_at"] = df["period_start"]
    df["exported_at"] = pd.to_datetime(df["exported_at"])
    p = tmp_path / name
    df.to_parquet(p, index=False)
    return str(p)


def line(lid, period, amount=1000, exported="2026-03-01", status="paid",
         region="NA", currency="USD"):
    return {"invoice_line_id": lid, "invoice_id": lid.split("-L")[0], "customer_id": 1,
            "subscription_id": "SUB-1", "period_start": period, "period_end": period,
            "months_covered": 1, "line_amount_cents": amount, "line_type": "charge",
            "invoice_status": status, "exported_at": exported,
            "region": region, "billing_currency": currency}


def test_open_period_line_is_inserted(con, tmp_path):
    c, ing, tp = con
    p = write_lines(tp, "a.parquet", [line("INV-1-L1", "2026-03-01")])
    r = ing.load_invoice_batch(c, p, "b1")
    assert r["inserted"] == 1 and r["deferred_to_adjustment"] == 0


def test_replay_of_same_batch_inserts_nothing(con, tmp_path):
    c, ing, tp = con
    p = write_lines(tp, "a.parquet", [line("INV-1-L1", "2026-03-01"),
                                      line("INV-2-L1", "2026-03-01")])
    ing.load_invoice_batch(c, p, "b1")
    r = ing.load_invoice_batch(c, p, "b1-replay")
    assert r["inserted"] == 0
    assert r["already_present_skipped"] == 2
    assert c.execute("select count(*) from raw_invoice_lines").fetchone()[0] == 2


def test_line_for_closed_period_is_deferred_not_written(con, tmp_path):
    c, ing, tp = con
    ing.close_period(c, "2026-02-01")
    p = write_lines(tp, "late.parquet", [line("INV-9-L1", "2026-02-01")])
    r = ing.load_invoice_batch(c, p, "late")
    assert r["inserted"] == 0 and r["deferred_to_adjustment"] == 1
    assert c.execute("select count(*) from raw_invoice_lines").fetchone()[0] == 0
    ppa = c.execute("select original_period, target_period from prior_period_adjustments").fetchone()
    assert str(ppa[0]) == "2026-02-01" and str(ppa[1]) == "2026-03-01"
    assert c.execute("select count(*) from restatement_log").fetchone()[0] == 1


def test_deferred_line_is_not_deferred_twice(con, tmp_path):
    c, ing, tp = con
    ing.close_period(c, "2026-02-01")
    p = write_lines(tp, "late.parquet", [line("INV-9-L1", "2026-02-01")])
    ing.load_invoice_batch(c, p, "late")
    r = ing.load_invoice_batch(c, p, "late-again")
    assert r["deferred_to_adjustment"] == 0
    assert c.execute("select count(*) from prior_period_adjustments").fetchone()[0] == 1


def test_closing_a_period_closes_everything_before_it(con):
    c, ing, _ = con
    assert ing.close_period(c, "2026-02-01") == 2
    assert c.execute("select count(*) from close_periods where status='open'").fetchone()[0] == 1


def test_mixed_batch_splits_by_period_status(con, tmp_path):
    c, ing, tp = con
    ing.close_period(c, "2026-01-01")
    p = write_lines(tp, "mix.parquet", [line("INV-1-L1", "2026-01-01"),
                                        line("INV-2-L1", "2026-03-01")])
    r = ing.load_invoice_batch(c, p, "mix")
    assert r["inserted"] == 1 and r["deferred_to_adjustment"] == 1


def test_cross_region_duplicate_is_quarantined_not_inserted(tmp_path):
    """The same invoice line offered by a second region is a migration
    artifact. It must be quarantined, and the global total must not move."""
    import pandas as pd
    from src import ingest

    db = tmp_path / "t.duckdb"
    os.environ["REVENUE_DB"] = str(db)
    ingest.DB = str(db)
    con = ingest.connect()
    ingest.seed_periods(con, "2026-01-01", "2026-03-01")

    base = dict(invoice_id="INV-1", customer_id=1, subscription_id="SUB-1",
                period_start=pd.Timestamp("2026-01-01"),
                period_end=pd.Timestamp("2026-02-01"), months_covered=1,
                line_amount_cents=5000, line_type="charge",
                invoice_status="paid", issued_at=pd.Timestamp("2026-01-01"))
    rows = [
        {**base, "invoice_line_id": "L1", "region": "NA", "billing_currency": "USD",
         "exported_at": pd.Timestamp("2026-02-01")},
        # same line, second region, later export: not a new event
        {**base, "invoice_line_id": "L1", "region": "EMEA", "billing_currency": "USD",
         "exported_at": pd.Timestamp("2026-02-03")},
    ]
    p = tmp_path / "lines.parquet"
    pd.DataFrame(rows).to_parquet(p, index=False)

    res = ingest.load_invoice_batch(con, str(p), "b1")
    assert res["quarantined_cross_region"] == 1
    assert res["inserted"] == 1
    regions = con.execute(
        "select count(distinct region) from raw_invoice_lines").fetchone()[0]
    assert regions == 1
    total = con.execute(
        "select sum(line_amount_cents) from raw_invoice_lines").fetchone()[0]
    assert total == 5000, "a cross-region copy must not double the global total"
    con.close()


def test_closed_month_keeps_its_frozen_fx_rate(tmp_path):
    """A corrected rate published after a close is recorded and held. It must
    not change what a closed month reports."""
    import pandas as pd
    from src import ingest

    db = tmp_path / "fx.duckdb"
    os.environ["REVENUE_DB"] = str(db)
    ingest.DB = str(db)
    con = ingest.connect()
    ingest.seed_periods(con, "2026-01-01", "2026-03-01")

    v1 = pd.DataFrame([{"rate_month": pd.Timestamp("2026-01-01"), "currency": "EUR",
                        "rate_version": 1, "rate_usd_ppm": 1_085_000,
                        "published_at": pd.Timestamp("2026-02-01")}])
    p1 = tmp_path / "fx1.parquet"; v1.to_parquet(p1, index=False)
    ingest.load_fx_rates(con, str(p1), "fx-1")

    ingest.close_period(con, "2026-01-01")
    frozen = con.execute("select fx_rate_version_at_close from close_periods "
                         "where period_month = date '2026-01-01'").fetchone()[0]
    assert frozen == 1

    v2 = v1.copy()
    v2["rate_version"] = 2
    v2["rate_usd_ppm"] = 1_120_000
    p2 = tmp_path / "fx2.parquet"; v2.to_parquet(p2, index=False)
    res = ingest.load_fx_rates(con, str(p2), "fx-2-late")

    assert res["late_versions_on_closed_periods_held"] == 1
    logged = con.execute("select count(*) from restatement_log where action = "
                         "'fx_rate_held_frozen_for_closed_period'").fetchone()[0]
    assert logged == 1, "holding a rate back must leave an audit trail"
    still = con.execute("select fx_rate_version_at_close from close_periods "
                        "where period_month = date '2026-01-01'").fetchone()[0]
    assert still == 1
    con.close()
