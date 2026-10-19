"""Inject known defects into the SYNTHETIC ledger and return ground-truth labels.

Labels go to a separate anomaly_labels table that models never read.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DUPLICATE = "duplicate_ap_invoice"
OUTLIER = "amount_outlier"
OUT_OF_PERIOD = "out_of_period_posting"
MISMATCH = "ap_gl_mismatch"
MISSING_CC = "missing_cost_center"
ROUND_NUMBER = "round_number_pattern"


def n_for(cfg: dict, defect: str, ap_rows: int, gl_rows: int) -> int:
    spec = cfg["defect_rates"][defect]
    base = ap_rows if spec["of"] == "ap_rows" else gl_rows
    return int(round(spec["rate"] * base))


def add_ap_defects(ap: pd.DataFrame, cfg: dict, ap_total: int, gl_total: int,
                   end_date: pd.Timestamp, rng: np.random.Generator) -> pd.DataFrame:
    """Add duplicates, round-number amounts, and flag mismatch candidates.

    `ap` holds the base invoices (ap_total - n_dup rows). Sets are disjoint.
    """
    n_dup = n_for(cfg, DUPLICATE, ap_total, gl_total)
    n_round = n_for(cfg, ROUND_NUMBER, ap_total, gl_total)
    n_mis = n_for(cfg, MISMATCH, ap_total, gl_total)
    n = len(ap)
    perm = rng.permutation(n)
    dup_src = perm[:n_dup]
    round_idx = perm[n_dup:n_dup + n_round]
    mis_idx = perm[n_dup + n_round:n_dup + n_round + n_mis]

    ap = ap.copy()
    amount = ap["amount"].to_numpy().copy()
    limits = np.array(cfg["approval_limits"])
    amount[round_idx] = (rng.choice(limits, n_round) - rng.choice([0, 100, 250], n_round)).astype(float)
    defect = np.full(n, None, dtype=object)
    defect[round_idx] = ROUND_NUMBER
    defect[mis_idx] = MISMATCH
    ap["amount"] = amount
    ap["_defect"] = defect

    dups = ap.iloc[dup_src].copy()
    shift = pd.to_timedelta(rng.integers(0, 6, n_dup), unit="D")
    new_date = dups["invoice_date"] + shift
    dups["invoice_date"] = new_date.where(new_date <= end_date, dups["invoice_date"])
    dups["_defect"] = DUPLICATE
    return pd.concat([ap, dups], ignore_index=True)


def add_gl_defects(gl: pd.DataFrame, ap: pd.DataFrame, cfg: dict, acct_mean: dict,
                   rng: np.random.Generator):
    """Mutate GL in place-ish; returns (gl, labels_df).

    gl needs: entry_id, posting_ts, period, account_id, cost_center_id, debit, credit,
    source_doc_id, _line (1 = debit line, 2 = credit line).
    Outlier / out-of-period / mismatch edits change BOTH lines of a document so that
    debits still equal credits (only subledger reconciliation and statistics see them).
    """
    gl = gl.copy()
    ap_total, gl_total = len(ap), len(gl)
    labels = []

    def label(defect, rows, table="fct_gl_entry"):
        labels.append(pd.DataFrame({
            "defect_type": defect, "table_name": table,
            "record_id": rows["entry_id"].astype(str).to_numpy(),
            "source_doc_id": rows["source_doc_id"].to_numpy()}))

    je_docs = gl.loc[gl["source_doc_id"].str.startswith("JE-"), "source_doc_id"].unique()
    perm = rng.permutation(len(je_docs))
    n_out = n_for(cfg, OUTLIER, ap_total, gl_total) // 2
    out_docs = je_docs[perm[:n_out]]

    # --- amount outlier: 5x-10x the account's normal (mean) amount
    debit_lines = gl[(gl["_line"] == 1) & gl["source_doc_id"].isin(out_docs)]
    means = debit_lines["account_id"].map(acct_mean).to_numpy()
    new_amt = np.round(means * rng.uniform(5, 10, len(debit_lines)), 2)
    amap = dict(zip(debit_lines["source_doc_id"], new_amt))
    _set_doc_amount(gl, amap)
    label(OUTLIER, gl[gl["source_doc_id"].isin(out_docs)])

    # --- out-of-period: posted 1-30 days after the period close
    n_oop = n_for(cfg, OUT_OF_PERIOD, ap_total, gl_total) // 2
    last_periods = sorted(gl["period"].unique())[-2:]
    pool_mask = gl["source_doc_id"].isin(je_docs[perm[n_out:]]) & (gl["_line"] == 1) \
        & ~gl["period"].isin(last_periods)
    pool = gl.loc[pool_mask, "source_doc_id"].to_numpy()
    oop_docs = rng.choice(pool, n_oop, replace=False)
    offset = cfg["period_close_offset_days"]
    m = gl["source_doc_id"].isin(oop_docs)
    close = pd.PeriodIndex(gl.loc[m, "period"], freq="M").end_time.normalize() + pd.Timedelta(days=offset)
    doc_shift = dict(zip(oop_docs, rng.integers(1, 31, n_oop)))
    days = gl.loc[m, "source_doc_id"].map(doc_shift).to_numpy()
    secs = gl.loc[m, "posting_ts"].dt.hour * 3600
    gl.loc[m, "posting_ts"] = close + pd.to_timedelta(days, unit="D") + pd.to_timedelta(secs.to_numpy() + 600, unit="s")
    label(OUT_OF_PERIOD, gl[m])

    # --- AP subledger vs GL mismatch: GL amount differs from invoice amount
    mis = ap[ap["_defect"] == MISMATCH]
    up = rng.random(len(mis)) < 0.5
    f = np.where(up, rng.uniform(1.05, 1.30, len(mis)), rng.uniform(0.70, 0.95, len(mis)))
    mamap = dict(zip(mis["invoice_id"], np.round(mis["amount"].to_numpy() * f, 2)))
    _set_doc_amount(gl, mamap)
    label(MISMATCH, gl[gl["source_doc_id"].isin(mis["invoice_id"])])

    # --- missing cost center on expense debit lines (not already touched)
    touched = set(out_docs) | set(oop_docs) | set(mis["invoice_id"])
    cand = gl[(gl["_line"] == 1) & gl["cost_center_id"].notna() & ~gl["source_doc_id"].isin(touched)]
    n_miss = n_for(cfg, MISSING_CC, ap_total, gl_total)
    pick = cand.iloc[np.sort(rng.choice(len(cand), n_miss, replace=False))]
    gl.loc[pick.index, "cost_center_id"] = pd.NA
    label(MISSING_CC, pick)

    # --- AP-level labels (duplicates, round numbers, mismatch candidates)
    ap_lab = ap[ap["_defect"].notna()]
    labels.append(pd.DataFrame({
        "defect_type": ap_lab["_defect"].to_numpy(), "table_name": "fct_ap_invoice",
        "record_id": ap_lab["invoice_id"].to_numpy(), "source_doc_id": ap_lab["invoice_id"].to_numpy()}))

    out = pd.concat(labels, ignore_index=True)
    out.insert(0, "label_id", np.arange(1, len(out) + 1))
    return gl, out


def _set_doc_amount(gl: pd.DataFrame, amap: dict) -> None:
    for line, col in ((1, "debit"), (2, "credit")):
        m = (gl["_line"] == line) & gl["source_doc_id"].isin(amap)
        gl.loc[m, col] = gl.loc[m, "source_doc_id"].map(amap).to_numpy()
