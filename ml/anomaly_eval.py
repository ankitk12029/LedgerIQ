"""Evaluate anomaly methods against the seeded ground truth (anomaly_labels).

Everything is measured at DOCUMENT level (an AP invoice or a manual journal entry) inside one evaluation window, so rules,
the time-series model and the row-level model are comparable:
  recall(method, defect)   = labelled docs of that defect that the method alerted / labelled docs of that defect
  precision(method)        = alerted docs that carry ANY seeded defect / alerted docs
  precision_for_type       = alerted docs that carry THAT defect / alerted docs  (low for generic methods by construction)
Seeded business events (hiring surge, vendor price rise, settlement) are NOT defects, so alerting on them counts as a false positive.
"""
from __future__ import annotations

import pandas as pd


def doc_labels(labels: pd.DataFrame) -> pd.DataFrame:
    """Distinct (defect_type, doc_id). Labels may carry two GL lines plus the AP row for one document."""
    return labels.rename(columns={"source_doc_id": "doc_id"})[["defect_type", "doc_id"]].drop_duplicates()


def evaluate(docs: pd.DataFrame, labels: pd.DataFrame, alerts: dict, window_start: str, extra_methods: dict | None = None) -> pd.DataFrame:
    """alerts: method -> set of doc_ids. Returns one row per (method, defect_type or ALL)."""
    in_win = set(docs.loc[docs["period"] >= window_start, "doc_id"])
    lab = doc_labels(labels)
    lab = lab[lab["doc_id"].isin(in_win)]
    methods = {m: set(a) & in_win for m, a in alerts.items()}
    methods.update({m: set().union(*(methods[x] for x in parts)) for m, parts in (extra_methods or {}).items()})
    any_lab = set(lab["doc_id"])
    rows = []
    for m, a in methods.items():
        for d in [*sorted(lab["defect_type"].unique()), "ALL"]:
            truth = any_lab if d == "ALL" else set(lab.loc[lab["defect_type"] == d, "doc_id"])
            caught = len(a & truth)
            rows.append({
                "method": m, "defect_type": d, "labelled_docs": len(truth), "caught_docs": caught,
                "recall": caught / len(truth) if truth else None,
                "alerts": len(a), "alerts_true_any": len(a & any_lab),
                "precision": len(a & any_lab) / len(a) if a else None,
                "precision_for_type": caught / len(a) if a else None})
    return pd.DataFrame(rows)


def ts_day_metrics(docs: pd.DataFrame, labels: pd.DataFrame, flagged_days: pd.DataFrame, window_start: str, defect: str = "amount_outlier") -> dict:
    """Time-series model grain: (account, day). A flagged day is correct if it holds a seeded document of `defect`."""
    lab = doc_labels(labels)
    lab = lab[lab["defect_type"] == defect]
    d = docs[(docs["period"] >= window_start)]
    truth_days = d[d["doc_id"].isin(set(lab["doc_id"]))][["account_id", "doc_date"]].drop_duplicates()
    flagged = flagged_days[["account_id", "doc_date"]].drop_duplicates()
    hit = flagged.merge(truth_days, on=["account_id", "doc_date"])
    return {"defect_type": defect, "flagged_account_days": len(flagged), "labelled_account_days": len(truth_days),
            "true_positive_days": len(hit),
            "precision": len(hit) / len(flagged) if len(flagged) else None,
            "recall": len(hit) / len(truth_days) if len(truth_days) else None}
