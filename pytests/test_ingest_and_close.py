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


def line(lid, period, amount=1000, exported="2026-03-01", status="paid"):
    return {"invoice_line_id": lid, "invoice_id": lid.split("-L")[0], "customer_id": 1,
            "subscription_id": "SUB-1", "period_start": period, "period_end": period,
            "months_covered": 1, "line_amount_cents": amount, "line_type": "charge",
            "invoice_status": status, "exported_at": exported}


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
