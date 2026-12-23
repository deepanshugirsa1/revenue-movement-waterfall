"""Generate two billing-source extracts for a subscription business.

Source A: subscription versions (SCD Type 2) from a subscription-management system.
Source B: invoice lines from the billing system.

Invoice lines are emitted per subscription version window, so recognized revenue
per month equals that month's MRR by construction. Defects are then layered on
top (duplicate re-exports, drafts, voids, credit notes) so that a pipeline which
handles them correctly reproduces the tie-out, and one that does not cannot.
"""
from __future__ import annotations
import argparse, os
import numpy as np
import pandas as pd

MONTHS = 36
START = pd.Timestamp("2024-01-01")
PLANS = np.array(["starter", "team", "business"])
PLAN_PRICE_CENTS = np.array([1200, 2500, 4500])  # per seat per month, USD reference

# Each customer is billed and stored in one region, in one currency. Amount
# columns are MINOR UNITS OF THE BILLING CURRENCY, not cents of USD.
REGIONS = np.array(["NA", "EMEA", "APAC"])
REGION_WEIGHTS = np.array([0.42, 0.31, 0.27])
REGION_CURRENCIES = {
    "NA":   (np.array(["USD", "CAD"]),               np.array([0.80, 0.20])),
    "EMEA": (np.array(["EUR", "GBP"]),               np.array([0.62, 0.38])),
    "APAC": (np.array(["AUD", "SGD", "HKD"]),        np.array([0.40, 0.35, 0.25])),
}
# USD per one unit of currency, in micro units (1e6). Integers keep the
# conversion exact and reproducible; a float rate cannot tie to the cent.
FX_USD_PPM_BASE = {"USD": 1_000_000, "CAD": 730_000, "EUR": 1_085_000,
                   "GBP": 1_265_000, "AUD": 660_000, "SGD": 745_000, "HKD": 128_000}
# List price is set locally, not converted, which is how SaaS actually prices.
LOCAL_PRICE_FACTOR = {"USD": 1.00, "CAD": 1.35, "EUR": 0.95, "GBP": 0.80,
                      "AUD": 1.50, "SGD": 1.35, "HKD": 7.80}


def month_start(i: int) -> pd.Timestamp:
    return START + pd.DateOffset(months=int(i))


def simulate(n_customers: int, seed: int):
    rng = np.random.default_rng(seed)
    n = n_customers
    cohort = rng.integers(0, MONTHS, n)
    cohort = np.minimum(cohort, rng.integers(0, MONTHS, n))  # skew early
    plan = rng.integers(0, 3, n)
    region = rng.choice(np.arange(3), size=n, p=REGION_WEIGHTS)
    currency = np.empty(n, dtype=object)
    for ri, rname in enumerate(REGIONS):
        who = np.flatnonzero(region == ri)
        ccy, w = REGION_CURRENCIES[rname]
        currency[who] = rng.choice(ccy, size=who.size, p=w)
    seats = np.clip(rng.lognormal(2.6, 0.75, n).astype(int), 1, 2000)
    term_annual = rng.random(n) < 0.30

    active = np.zeros(n, dtype=bool)
    ever = np.zeros(n, dtype=bool)
    states = []  # (month, cust, plan, seats)
    for m in range(MONTHS):
        starting = (cohort == m) & (~active)
        active = active | starting
        ever = ever | starting

        live = active.copy()
        if live.any():
            r = rng.random(n)
            exp = live & (r < 0.060)
            con = live & (r >= 0.060) & (r < 0.090)
            seats = np.where(exp, np.ceil(seats * rng.uniform(1.10, 1.45, n)).astype(int), seats)
            seats = np.where(con, np.maximum(1, np.floor(seats * rng.uniform(0.60, 0.90, n)).astype(int)), seats)
            up = live & (rng.random(n) < 0.012) & (plan < 2)
            plan = np.where(up, plan + 1, plan)
            churn = live & (rng.random(n) < 0.022)
            active = active & ~churn
        back = (~active) & ever & (rng.random(n) < 0.004)
        active = active | back

        idx = np.flatnonzero(active)
        if idx.size:
            states.append(pd.DataFrame({
                "month_idx": m, "customer_id": idx,
                "plan_idx": plan[idx], "seats": seats[idx],
            }))
    st = pd.concat(states, ignore_index=True)
    cust = st["customer_id"].to_numpy()
    st["region"] = REGIONS[region[cust]]
    st["billing_currency"] = currency[cust]
    factor = np.array([LOCAL_PRICE_FACTOR[c] for c in st["billing_currency"]])
    st["unit_price_cents"] = np.round(
        PLAN_PRICE_CENTS[st["plan_idx"].to_numpy()] * factor).astype("int64")
    st["mrr_cents"] = st["unit_price_cents"] * st["seats"]
    st["plan_code"] = PLANS[st["plan_idx"].to_numpy()]
    st["term"] = np.where(term_annual[st["customer_id"].to_numpy()], "annual", "monthly")
    st["cohort_idx"] = cohort[st["customer_id"].to_numpy()]
    return st.sort_values(["customer_id", "month_idx"], ignore_index=True)


def to_versions(st: pd.DataFrame) -> pd.DataFrame:
    """Compress contiguous identical months into SCD Type 2 version rows."""
    g = st.groupby("customer_id", sort=False)
    changed = (
        (st["plan_code"] != g["plan_code"].shift())
        | (st["seats"] != g["seats"].shift())
        | (st["billing_currency"] != g["billing_currency"].shift())
        | (st["month_idx"] != g["month_idx"].shift() + 1)
    )
    st = st.assign(version_no=changed.groupby(st["customer_id"]).cumsum().astype(int))
    v = st.groupby(["customer_id", "version_no"], as_index=False).agg(
        first_month=("month_idx", "min"), last_month=("month_idx", "max"),
        plan_code=("plan_code", "first"), seats=("seats", "first"),
        unit_price_cents=("unit_price_cents", "first"), mrr_cents=("mrr_cents", "first"),
        term=("term", "first"), cohort_idx=("cohort_idx", "first"),
        region=("region", "first"), billing_currency=("billing_currency", "first"),
    )
    v["subscription_id"] = "SUB-" + v["customer_id"].astype(str).str.zfill(7)
    v["valid_from"] = [month_start(i) for i in v["first_month"]]
    v["valid_to"] = [month_start(i + 1) for i in v["last_month"]]
    v["is_current"] = v["last_month"] == MONTHS - 1
    v["status"] = np.where(v["is_current"], "active", "closed")
    return v


def to_invoice_lines(v: pd.DataFrame, rng) -> pd.DataFrame:
    """One line per version window (monthly terms: one per month inside it)."""
    monthly = v[v["term"] == "monthly"]
    rep = (monthly["last_month"] - monthly["first_month"] + 1).to_numpy()
    base = monthly.loc[monthly.index.repeat(rep)].copy()
    offs = np.concatenate([np.arange(k) for k in rep]) if len(rep) else np.array([], dtype=int)
    base["period_from_idx"] = base["first_month"].to_numpy() + offs
    base["months_covered"] = 1

    ann = v[v["term"] == "annual"].copy()
    ann["period_from_idx"] = ann["first_month"]
    ann["months_covered"] = ann["last_month"] - ann["first_month"] + 1

    lines = pd.concat([base, ann], ignore_index=True)
    lines["line_amount_cents"] = lines["mrr_cents"] * lines["months_covered"]
    lines["period_start"] = [month_start(i) for i in lines["period_from_idx"]]
    lines["period_end"] = [month_start(i + m) for i, m in
                           zip(lines["period_from_idx"], lines["months_covered"])]
    lines["invoice_id"] = ("INV-" + lines["customer_id"].astype(str).str.zfill(7)
                           + "-" + lines["period_from_idx"].astype(str).str.zfill(2))
    lines["invoice_line_id"] = lines["invoice_id"] + "-" + lines["version_no"].astype(str)
    lines["line_type"] = "charge"
    lines["invoice_status"] = "paid"
    lines["issued_at"] = lines["period_start"]
    return lines[["invoice_line_id", "invoice_id", "customer_id", "subscription_id",
                  "period_start", "period_end", "months_covered", "line_amount_cents",
                  "line_type", "invoice_status", "issued_at", "period_from_idx",
                  "region", "billing_currency"]]


def inject_defects(lines: pd.DataFrame, rng, open_month_idx: int):
    """Layer the four real-world defects onto the clean line set."""
    lines = lines.copy()
    lines["exported_at"] = pd.Timestamp("2026-12-01")

    # 1. drafts: lines for the open month are not finalized yet
    draft_mask = lines["period_from_idx"] == open_month_idx
    lines.loc[draft_mask, "invoice_status"] = "draft"

    # 2. voids: a slice of lines voided and reissued at the same amount
    cand = np.flatnonzero((~draft_mask).to_numpy())
    void_idx = rng.choice(cand, size=int(len(cand) * 0.004), replace=False)
    reissue = lines.iloc[void_idx].copy()
    lines.iloc[void_idx, lines.columns.get_loc("invoice_status")] = "void"
    reissue["invoice_line_id"] = reissue["invoice_line_id"] + "-R"
    reissue["invoice_status"] = "paid"

    # 3. credit notes: an overcharge line paired with an equal negative credit note
    cand2 = np.flatnonzero((~draft_mask).to_numpy())
    cn_idx = rng.choice(cand2, size=int(len(cand2) * 0.005), replace=False)
    over = lines.iloc[cn_idx].copy()
    over["invoice_line_id"] = over["invoice_line_id"] + "-OC"
    over["line_amount_cents"] = (over["line_amount_cents"] * 0.25).round().astype("int64")
    credit = over.copy()
    credit["invoice_line_id"] = credit["invoice_line_id"].str.replace("-OC", "-CN", regex=False)
    credit["line_amount_cents"] = -credit["line_amount_cents"]
    credit["line_type"] = "credit_note"

    out = pd.concat([lines, reissue, over, credit], ignore_index=True)

    # 4. duplicate re-exports of the same line id, with a later export timestamp
    dup_idx = rng.choice(len(out), size=int(len(out) * 0.004), replace=False)
    dup = out.iloc[dup_idx].copy()
    dup["exported_at"] = pd.Timestamp("2026-12-02")
    out = pd.concat([out, dup], ignore_index=True)

    # 5. cross-region duplicate: the same line re-emitted by a SECOND region's
    # extract, which is what a half-finished regional migration produces. The
    # amount is identical, so it is invisible to a per-region row count and
    # double counts in the global roll-up unless it is caught on arrival.
    other = {"NA": "EMEA", "EMEA": "APAC", "APAC": "NA"}
    xr_idx = rng.choice(len(out), size=max(1, int(len(out) * 0.0015)), replace=False)
    xr = out.iloc[xr_idx].copy()
    xr["region"] = xr["region"].map(other)
    xr["exported_at"] = pd.Timestamp("2026-12-03")
    out = pd.concat([out, xr], ignore_index=True)
    return out.sample(frac=1.0, random_state=7).reset_index(drop=True)


def fx_rates(rng, closed_through_idx: int) -> pd.DataFrame:
    """Dated USD conversion rates, in integer micro units, one row per
    currency-month-version. Version 1 is what was known at the time.

    Version 2 is the trap: a corrected rate published AFTER a month was closed.
    A pipeline that simply takes the latest rate silently restates a month
    Finance already reported, and the ARR of a closed quarter changes without
    anyone asking for it. The frozen-rate rule is what prevents that."""
    rows = []
    for m in range(MONTHS):
        month = month_start(m)
        for ccy, base in FX_USD_PPM_BASE.items():
            drift = 1.0 if ccy == "USD" else float(
                1.0 + 0.06 * np.sin(m / 7.0) + rng.normal(0, 0.004))
            rows.append({"rate_month": month, "currency": ccy, "rate_version": 1,
                         "rate_usd_ppm": int(round(base * drift)),
                         "published_at": month_start(m + 1)})
    df = pd.DataFrame(rows)

    # a late correction on two already-closed months, for two currencies
    corrected = df[(df["rate_month"].isin([month_start(closed_through_idx - 1),
                                           month_start(closed_through_idx)]))
                   & (df["currency"].isin(["EUR", "AUD"]))].copy()
    corrected["rate_version"] = 2
    corrected["rate_usd_ppm"] = (corrected["rate_usd_ppm"] * 1.004).round().astype("int64")
    corrected["published_at"] = pd.Timestamp("2026-12-20")
    return pd.concat([df, corrected], ignore_index=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--customers", type=int, default=int(os.environ.get("CUSTOMERS", 60000)))
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="data/raw")
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    os.makedirs(a.out, exist_ok=True)

    st = simulate(a.customers, a.seed)
    v = to_versions(st)
    lines = to_invoice_lines(v, rng)
    open_month_idx = MONTHS - 1
    lines = inject_defects(lines, rng, open_month_idx)

    fx = fx_rates(rng, MONTHS - 3)
    fx.to_parquet(f"{a.out}/source_fx_rates.parquet", index=False)

    vcols = ["subscription_id", "customer_id", "version_no", "valid_from", "valid_to",
             "plan_code", "seats", "unit_price_cents", "mrr_cents", "term", "status",
             "cohort_idx", "region", "billing_currency"]
    v[vcols].to_parquet(f"{a.out}/source_subscription_versions.parquet", index=False)

    # Batch 1 is everything finalized; batch 2 is the late arrival after close.
    late = lines["invoice_status"] == "draft"
    b1 = lines[~late].drop(columns=["period_from_idx"])
    b2 = lines[late].copy()
    b2["invoice_status"] = "paid"
    b2["exported_at"] = pd.Timestamp("2026-12-20")
    b2 = b2.drop(columns=["period_from_idx"])
    # the late batch also carries two invoices belonging to an already closed month
    closed_extra = (lines[(lines["period_from_idx"] == MONTHS - 3) &
                          (lines["invoice_status"] == "paid")]
                    .drop_duplicates(subset=["invoice_line_id"]).head(2000).copy())
    closed_extra["invoice_line_id"] = closed_extra["invoice_line_id"] + "-LATE"
    closed_extra["exported_at"] = pd.Timestamp("2026-12-20")
    b2 = pd.concat([b2, closed_extra.drop(columns=["period_from_idx"])], ignore_index=True)

    b1.to_parquet(f"{a.out}/source_invoice_lines_batch1.parquet", index=False)
    b2.to_parquet(f"{a.out}/source_invoice_lines_batch2.parquet", index=False)
    print(f"customers={a.customers} versions={len(v):,} "
          f"invoice_lines_batch1={len(b1):,} invoice_lines_batch2={len(b2):,} "
          f"customer_months={len(st):,} fx_rates={len(fx):,} "
          f"regions={v['region'].nunique()} currencies={v['billing_currency'].nunique()}")


if __name__ == "__main__":
    main()
