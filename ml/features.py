"""Document-level features for row-level anomaly scoring (SYNTHETIC ledger).

A "document" is one expense posting: the expense debit line of an AP invoice or a manual journal entry.
Account statistics come from a training window only, so the model never sees the evaluation period's distribution.
Approval limits are a known policy parameter, not a label, so using them is not leakage.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

APPROVAL_LIMITS = [5000, 10000, 25000, 50000]   # same policy values as data_gen/config.yaml
CANDIDATE_FEATURES = ["log_amount_z", "is_round_amount", "pct_below_limit", "day_of_week", "day_of_month", "is_weekend",
                      "vendor_gap_days", "is_ap"]
# Chosen on the DEV window (dev F1 0.709 vs 0.038 for all eight): day-of-week, day-of-month, weekend and vendor-gap features
# are pure noise for amount-based defects and dilute the forest's random splits.
FEATURES = ["log_amount_z", "is_round_amount", "pct_below_limit"]


def build_docs(gl: pd.DataFrame, ap: pd.DataFrame, acct: pd.DataFrame) -> pd.DataFrame:
    """One row per AP/manual-JE document using the posted GL expense debit line."""
    gl = gl.merge(acct[["account_id", "account_type"]], on="account_id")
    d = gl[(gl["account_type"] == "expense") & (gl["debit"] > 0) & gl["source_system"].isin(["AP_SUBLEDGER", "MANUAL_JE"])].copy()
    d["doc_date"] = pd.to_datetime(d["posting_ts"]).dt.normalize()
    docs = d.rename(columns={"source_doc_id": "doc_id", "debit": "amount"})[
        ["doc_id", "source_system", "period", "doc_date", "account_id", "cost_center_id", "amount"]].reset_index(drop=True)
    docs["doc_type"] = np.where(docs["source_system"] == "AP_SUBLEDGER", "AP", "JE")
    vend = ap.set_index("invoice_id")["vendor_id"]
    docs["vendor_id"] = docs["doc_id"].map(vend)
    return docs.drop(columns="source_system")


def _key(docs: pd.DataFrame) -> pd.Series:
    """Amount scales differ by posting type (vendor-driven AP vs journal entries), so statistics are per account x type."""
    return docs["account_id"].astype(str) + "|" + docs["doc_type"]


def fit_account_stats(docs: pd.DataFrame, train_mask: pd.Series) -> pd.DataFrame:
    """Mean and std of log amount per account x doc type on the training window."""
    t = docs[train_mask]
    g = np.log(t["amount"]).groupby(_key(t))
    return pd.DataFrame({"mean_log": g.mean(), "std_log": g.std().clip(lower=1e-6)})


def make_features(docs: pd.DataFrame, stats: pd.DataFrame, columns: list | None = None) -> pd.DataFrame:
    s = stats.reindex(_key(docs))
    amt = docs["amount"].to_numpy()
    f = pd.DataFrame(index=docs.index)
    f["log_amount_z"] = (np.log(amt) - s["mean_log"].to_numpy()) / s["std_log"].to_numpy()
    f["is_round_amount"] = (np.round(amt % 100, 2) == 0).astype(int)
    below = np.stack([np.where(amt <= lim, (lim - amt) / lim, 1.0) for lim in APPROVAL_LIMITS])
    f["pct_below_limit"] = below.min(axis=0)
    f["day_of_week"] = docs["doc_date"].dt.dayofweek
    f["day_of_month"] = docs["doc_date"].dt.day
    f["is_weekend"] = (f["day_of_week"] >= 5).astype(int)
    f["is_ap"] = (docs["doc_type"] == "AP").astype(int)
    # days since the same vendor's previous invoice; a vendor's first invoice gets the 365-day cap, journal entries get 0
    f["vendor_gap_days"] = 0.0
    ap = docs[docs["doc_type"] == "AP"].sort_values(["vendor_id", "doc_date", "doc_id"])
    gap = ap.groupby("vendor_id")["doc_date"].diff().dt.days.fillna(365).clip(upper=365)
    f.loc[gap.index, "vendor_gap_days"] = gap
    return f[columns or FEATURES]
