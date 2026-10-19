"""Generate the SYNTHETIC LedgerIQ ledger (GL / AP / AR / fixed assets) with seeded defects.

Usage: python data_gen/generate_ledger.py [--config data_gen/config.yaml] [--out data/generated]
Everything here is synthetic. Fixed seed in config.yaml makes output reproducible.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import fpa_tables
import numpy as np
import pandas as pd
import seed_anomalies as sa
import seed_events as ev
import yaml

# (account_id, name, type, cost_category, mean_amount)
ACCOUNTS = [
    (1000, "Cash", "asset", "balance_sheet", 0),
    (1100, "Accounts Receivable", "asset", "balance_sheet", 0),
    (1500, "Fixed Assets", "asset", "balance_sheet", 0),
    (2000, "Accounts Payable", "liability", "balance_sheet", 0),
    (2100, "Accrued Liabilities", "liability", "balance_sheet", 0),
    (4000, "Product Revenue", "revenue", "revenue", 0),
    (4100, "Service Revenue", "revenue", "revenue", 0),
    (4200, "Licensing Revenue", "revenue", "revenue", 0),
    (6000, "Raw Materials", "expense", "COGS", 4200),
    (6010, "Freight & Logistics", "expense", "COGS", 1500),
    (6100, "Salaries & Wages", "expense", "Payroll", 9000),
    (6110, "Benefits", "expense", "Payroll", 2500),
    (6200, "Software & Cloud", "expense", "IT", 2800),
    (6210, "IT Hardware", "expense", "IT", 3500),
    (6300, "Rent & Utilities", "expense", "Facilities", 4000),
    (6310, "Maintenance", "expense", "Facilities", 1200),
    (6400, "Legal & Consulting", "expense", "Professional", 6000),
    (6410, "Audit & Tax", "expense", "Professional", 5000),
    (6500, "Advertising", "expense", "Marketing", 3500),
    (6510, "Events", "expense", "Marketing", 2500),
    (6600, "Travel", "expense", "Travel", 900),
    (6700, "Office Supplies", "expense", "Supplies", 400),
    (6800, "Depreciation", "expense", "Depreciation", 3000),
]
ACCT_MEAN = {a[0]: a[4] for a in ACCOUNTS if a[2] == "expense"}
VENDOR_CATEGORIES = {  # category -> (weight, expense accounts)
    "Materials": (0.20, [6000]), "Logistics": (0.08, [6010]), "Software": (0.12, [6200]),
    "Hardware": (0.06, [6210]), "Facilities": (0.12, [6300, 6310]),
    "Professional": (0.14, [6400, 6410]), "Marketing": (0.12, [6500, 6510]),
    "Travel": (0.08, [6600]), "Supplies": (0.08, [6700]),
}
JE_ACCOUNTS = [(6100, 0.30, 2100), (6110, 0.15, 2100), (6800, 0.15, 1000), (6300, 0.10, 1000),
               (6600, 0.10, 1000), (6700, 0.10, 1000), (6200, 0.10, 1000)]
DEPARTMENTS = ["Manufacturing", "R&D", "Sales", "Marketing", "Finance", "IT", "HR", "Operations", "Legal", "Support"]
REGIONS = ["NA", "EMEA", "APAC", "LATAM"]


def zipf_weights(n: int, rng: np.random.Generator, s: float = 0.9) -> np.ndarray:
    w = 1.0 / np.arange(1, n + 1) ** s
    rng.shuffle(w)
    return w / w.sum()


def lognormal(rng, mean: np.ndarray, sigma: float = 0.6) -> np.ndarray:
    """Lognormal draws whose expected value is `mean`."""
    return mean * np.exp(rng.normal(-sigma ** 2 / 2, sigma, len(mean)))


def day_weights(days: pd.DatetimeIndex) -> np.ndarray:
    """Growth trend (1%/month), annual seasonality, Q4 bump, weekend dip."""
    idx = (days.year - days[0].year) * 12 + days.month - days[0].month
    seas = 1 + 0.2 * np.sin(2 * np.pi * (days.month - 1) / 12) + np.where(days.month.isin([11, 12]), 0.15, 0)
    w = np.asarray(1.01 ** np.asarray(idx) * np.asarray(seas) * np.where(days.dayofweek >= 5, 0.15, 1.0), dtype=float)
    return w / w.sum()


def sample_ts(days, w, n, rng) -> pd.Series:
    d = days[rng.choice(len(days), n, p=w)]
    secs = rng.integers(8 * 3600, 18 * 3600, n)
    return pd.Series(d + pd.to_timedelta(secs, unit="s"))


def build_dims(cfg, rng):
    r = cfg["rows"]
    acct = pd.DataFrame(ACCOUNTS, columns=["account_id", "account_name", "account_type", "cost_category", "_m"]).drop(columns="_m")
    combos = [(d, g) for d in DEPARTMENTS for g in REGIONS]
    pick = rng.permutation(len(combos))[: r["cost_centers"]]
    cc = pd.DataFrame({"cost_center_id": np.arange(1, r["cost_centers"] + 1),
                       "name": [f"{combos[i][0]} - {combos[i][1]}" for i in pick],
                       "region": [combos[i][1] for i in pick]})
    cats = list(VENDOR_CATEGORIES)
    cat_w = np.array([VENDOR_CATEGORIES[c][0] for c in cats])
    nv = r["vendors"]
    vend = pd.DataFrame({
        "vendor_id": [f"V{i:04d}" for i in range(1, nv + 1)],
        "name": [f"Synthetic Vendor {i:04d}" for i in range(1, nv + 1)],
        "category": rng.choice(cats, nv, p=cat_w / cat_w.sum()),
        "payment_terms": rng.choice(["NET15", "NET30", "NET45", "NET60"], nv, p=[0.1, 0.5, 0.25, 0.15]),
        "bank_account": ["SYN" + "".join(map(str, rng.integers(0, 10, 10))) for _ in range(nv)],  # fake; masking demo
    })
    ncu = r["customers"]
    cust = pd.DataFrame({
        "customer_id": [f"C{i:04d}" for i in range(1, ncu + 1)],
        "name": [f"Synthetic Customer {i:04d}" for i in range(1, ncu + 1)],
        "segment": rng.choice(["Enterprise", "Mid-Market", "SMB", "Government"], ncu, p=[0.2, 0.3, 0.4, 0.1]),
    })
    return acct, cc, vend, cust


def gl_pair(doc_id, ts, dr_acct, cr_acct, amount, cc, system):
    n = len(doc_id)
    common = {"posting_ts": ts.to_numpy(), "source_doc_id": np.asarray(doc_id), "source_system": system}
    dr = pd.DataFrame({**common, "account_id": dr_acct, "cost_center_id": pd.array(cc, dtype="Int64"),
                       "debit": amount, "credit": 0.0, "_line": 1})
    cr = pd.DataFrame({**common, "account_id": cr_acct, "cost_center_id": pd.array([pd.NA] * n, dtype="Int64"),
                       "debit": 0.0, "credit": amount, "_line": 2})
    return [dr, cr]


def main():
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("--config", default=str(Path(__file__).with_name("config.yaml")))
    ap_.add_argument("--out", default="data/generated")
    args = ap_.parse_args()
    cfg = yaml.safe_load(open(args.config))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(cfg["seed"])
    r = cfg["rows"]

    start = pd.Timestamp(cfg["start_date"])
    end = start + pd.DateOffset(months=cfg["months"]) - pd.Timedelta(days=1)
    days = pd.date_range(start, end, freq="D")
    w = day_weights(days)
    growth = lambda ts: 1.005 ** ((ts.dt.year - start.year) * 12 + ts.dt.month - start.month).to_numpy()  # noqa: E731

    acct, ccs, vend, cust = build_dims(cfg, rng)
    cc_ids = ccs["cost_center_id"].to_numpy()
    cc_w = zipf_weights(len(cc_ids), rng, 0.6)

    # ---------------- AP base invoices
    ap_total, ar_total, je_total = r["ap_invoices"], r["ar_invoices"], r["je_docs"]
    gl_total = 2 * (ap_total + ar_total + je_total)
    n_dup = sa.n_for(cfg, sa.DUPLICATE, ap_total, gl_total)
    n_base = ap_total - n_dup
    v_w = zipf_weights(len(vend), rng)
    v_scale = rng.lognormal(0, 0.5, len(vend))
    vi = rng.choice(len(vend), n_base, p=v_w)
    cat = vend["category"].to_numpy()[vi]
    acct_choice = np.array([rng.choice(VENDOR_CATEGORIES[c][1]) for c in cat])
    inv_ts = sample_ts(days, w, n_base, rng)
    amount = np.maximum(25.0, np.round(lognormal(rng, np.array([ACCT_MEAN[a] for a in acct_choice]) * v_scale[vi] * growth(inv_ts)), 2))
    ap = pd.DataFrame({"vendor_id": vend["vendor_id"].to_numpy()[vi], "invoice_date": inv_ts.dt.normalize(),
                       "amount": amount, "_account": acct_choice,
                       "_cc": rng.choice(cc_ids, n_base, p=cc_w), "_ts": inv_ts})
    ap, ev_price = ev.apply_vendor_price_increase(ap, vend, cfg)  # before defects: duplicates copy the new price
    ap = sa.add_ap_defects(ap, cfg, ap_total, gl_total, end, rng)
    ap, ev_settle = ev.apply_legal_settlement(ap, ccs, cfg)       # after defects: only clean, non-duplicated rows
    # duplicates reuse the source row's account/cost center; keep ts aligned with (possibly shifted) invoice_date
    ap["_ts"] = ap["invoice_date"] + (ap["_ts"] - ap["_ts"].dt.normalize())
    ap = ap.sort_values(["invoice_date", "vendor_id", "amount"], kind="stable").reset_index(drop=True)
    ap.insert(0, "invoice_id", [f"AP-{i:07d}" for i in range(1, len(ap) + 1)])
    for rec in ev_settle:
        rec["affected_invoice_id"] = ap.loc[ap["_event"] == rec["event_id"], "invoice_id"].iloc[0]
    terms = vend.set_index("vendor_id")["payment_terms"].str[3:].astype(int)
    ap["due_date"] = ap["invoice_date"] + pd.to_timedelta(ap["vendor_id"].map(terms).to_numpy(), unit="D")
    age = (end - ap["invoice_date"]).dt.days.to_numpy()
    ap["status"] = np.where(rng.random(len(ap)) < np.where(age > 75, 0.98, 0.30), "paid", "open")

    # ---------------- AR invoices
    ncu = len(cust)
    c_w = zipf_weights(ncu, rng)
    c_scale = rng.lognormal(0, 0.6, ncu)
    ci = rng.choice(ncu, ar_total, p=c_w)
    ar_ts = sample_ts(days, w, ar_total, rng)
    ar_amt = np.maximum(50.0, np.round(lognormal(rng, 8000 * c_scale[ci] * growth(ar_ts), 0.7), 2))
    ar = pd.DataFrame({"customer_id": cust["customer_id"].to_numpy()[ci], "invoice_date": ar_ts.dt.normalize(),
                       "amount": ar_amt, "_rev": rng.choice([4000, 4100, 4200], ar_total, p=[0.6, 0.3, 0.1]), "_ts": ar_ts})
    ar = ar.sort_values(["invoice_date", "customer_id"], kind="stable").reset_index(drop=True)
    ar.insert(0, "invoice_id", [f"AR-{i:07d}" for i in range(1, ar_total + 1)])
    ar["due_date"] = ar["invoice_date"] + pd.to_timedelta(rng.choice([30, 45, 60], ar_total, p=[0.6, 0.25, 0.15]), unit="D")
    age = (end - ar["invoice_date"]).dt.days.to_numpy()
    p_paid = np.where(age > 90, 0.93, 0.35)
    u = rng.random(ar_total)
    ar["status"] = np.where(u < p_paid, "paid", np.where(u < p_paid + 0.04, "partial", "open"))
    ar["paid_amount"] = np.where(ar["status"] == "paid", ar["amount"],
                                 np.where(ar["status"] == "partial", np.round(ar["amount"] * rng.uniform(0.3, 0.8, ar_total), 2), 0.0))

    # ---------------- manual journal entries
    je_ts = sample_ts(days, w, je_total, rng)
    ja = np.array([a for a, _, _ in JE_ACCOUNTS])
    jw = np.array([p for _, p, _ in JE_ACCOUNTS])
    jcr = {a: c for a, _, c in JE_ACCOUNTS}
    je_acct = rng.choice(ja, je_total, p=jw / jw.sum())
    je_amt = np.maximum(10.0, np.round(lognormal(rng, np.array([ACCT_MEAN[a] for a in je_acct]) * growth(je_ts)), 2))
    je_ids = np.array([f"JE-{i:07d}" for i in range(1, je_total + 1)])  # numbered in time order below
    order = np.argsort(je_ts.to_numpy(), kind="stable")
    je_ts, je_acct, je_amt = je_ts.iloc[order].reset_index(drop=True), je_acct[order], je_amt[order]
    je_cc = rng.choice(cc_ids, je_total, p=cc_w)
    je_amt, ev_hire = ev.apply_hiring_surge(je_ts, je_acct, je_cc, je_amt, ccs, cfg)

    # ---------------- GL lines
    parts = []
    parts += gl_pair(ap["invoice_id"].to_numpy(), ap["_ts"], ap["_account"].to_numpy(), 2000, ap["amount"].to_numpy(), ap["_cc"].to_numpy(), "AP_SUBLEDGER")
    parts += gl_pair(ar["invoice_id"].to_numpy(), ar["_ts"], 1100, ar["_rev"].to_numpy(), ar["amount"].to_numpy(), [pd.NA] * ar_total, "AR_SUBLEDGER")
    parts += gl_pair(je_ids, je_ts, je_acct, np.array([jcr[a] for a in je_acct]), je_amt, je_cc, "MANUAL_JE")
    gl = pd.concat(parts, ignore_index=True)
    gl["posting_ts"] = pd.to_datetime(gl["posting_ts"])
    gl = gl.sort_values(["posting_ts", "source_doc_id", "_line"], kind="stable").reset_index(drop=True)
    gl.insert(0, "entry_id", np.arange(1, len(gl) + 1))
    gl["period"] = gl["posting_ts"].dt.strftime("%Y-%m")
    ap["gl_entry_id"] = ap["invoice_id"].map(gl.loc[gl["_line"] == 1].set_index("source_doc_id")["entry_id"])

    gl, labels = sa.add_gl_defects(gl, ap, cfg, ACCT_MEAN, rng)
    gl = gl.sort_values("entry_id").reset_index(drop=True)
    gl["debit"], gl["credit"] = gl["debit"].round(2), gl["credit"].round(2)

    # ---------------- fixed assets
    nfa = r["fixed_assets"]
    fa_start = pd.Timestamp(cfg["fixed_asset_earliest"])
    span = (end - fa_start).days
    fa = pd.DataFrame({
        "asset_id": [f"FA-{i:05d}" for i in range(1, nfa + 1)],
        "in_service_date": (fa_start + pd.to_timedelta(rng.integers(0, span, nfa), unit="D")),
        "cost": np.maximum(500.0, np.round(lognormal(rng, np.full(nfa, 40000.0), 1.0), 2)),
        "useful_life_months": rng.choice([36, 60, 84, 120], nfa, p=[0.25, 0.4, 0.2, 0.15]),
        "depreciation_method": rng.choice(["straight_line", "declining_balance"], nfa, p=[0.85, 0.15]),
    }).sort_values("in_service_date", kind="stable").reset_index(drop=True)
    fa["asset_id"] = [f"FA-{i:05d}" for i in range(1, nfa + 1)]

    # ---------------- FP&A layer (calendar, hierarchies, budget, owner forecast, drivers) + event ground truth
    jw_payroll = {a: p for a, p, _ in JE_ACCOUNTS}[6100] / sum(p for _, p, _ in JE_ACCOUNTS)
    fpa = fpa_tables.build_fpa(cfg, gl, acct, ccs, cc_w, days, w,
                               {"je_docs": je_total, "payroll_share": jw_payroll, "payroll_mean": ACCT_MEAN[6100]}, start, end)
    events = pd.DataFrame(ev_hire + ev_price + ev_settle).sort_values("event_id").reset_index(drop=True)
    for c in ("cost_center_id", "account_id"):
        events[c] = events[c].astype("Int64")

    # ---------------- write
    gl_out = gl[["entry_id", "posting_ts", "period", "account_id", "cost_center_id", "debit", "credit", "source_doc_id", "source_system"]]
    ap_out = ap[["invoice_id", "vendor_id", "invoice_date", "due_date", "amount", "status", "gl_entry_id"]]
    ar_out = ar[["invoice_id", "customer_id", "invoice_date", "due_date", "amount", "paid_amount", "status"]]
    tables = {"dim_account": acct, "dim_cost_center": ccs, "dim_vendor": vend, "dim_customer": cust,
              "fct_gl_entry": gl_out, "fct_ap_invoice": ap_out, "fct_ar_invoice": ar_out,
              "fct_fixed_asset": fa, "anomaly_labels": labels, **fpa, "business_events": events}
    manifest = {"synthetic": True, "seed": cfg["seed"], "start_date": cfg["start_date"], "end_date": str(end.date()),
                "row_counts": {}, "defect_counts": {}, "sha256": {}, "defect_rates_config": cfg["defect_rates"]}
    for name, df in tables.items():
        p = out / f"{name}.csv"
        df.to_csv(p, index=False, float_format="%.2f", date_format="%Y-%m-%d %H:%M:%S" if "posting_ts" in df.columns else "%Y-%m-%d")
        manifest["row_counts"][name] = int(len(df))
        manifest["sha256"][name] = hashlib.sha256(p.read_bytes()).hexdigest()
    for (d, t), n in labels.groupby(["defect_type", "table_name"]).size().items():
        manifest["defect_counts"].setdefault(d, {})[t] = int(n)
    (out / "data_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    print(json.dumps({"row_counts": manifest["row_counts"], "defect_counts": manifest["defect_counts"]}, indent=2))


if __name__ == "__main__":
    main()
