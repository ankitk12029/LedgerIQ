"""Row-level anomaly scoring with an IsolationForest (unsupervised; labels are used only to pick the alert rate on a dev split).

Windows (by GL period):  train < 2025-04  |  dev 2025-04..2025-09  |  test >= 2025-10
  1. account statistics and the forest are fit on the TRAIN window only
  2. the alert rate is chosen on DEV by F1 against the two defect types a row-level model can plausibly see
     (amount_outlier, round_number_pattern); the score threshold is that quantile of the DEV scores
  3. results are reported on TEST, which nothing above touched

Usage (offline, CSV source):  python ml/train_isolation_forest.py [--data data/generated]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

sys.path.insert(0, str(Path(__file__).parent))
import anomaly_eval as ae  # noqa: E402
import features as ft  # noqa: E402

DEV_START, TEST_START = "2025-04", "2025-10"
TARGET_DEFECTS = ["amount_outlier", "round_number_pattern"]
RATES = [0.002, 0.005, 0.01, 0.02, 0.05]
PARAMS = {"n_estimators": 300, "max_samples": "auto", "contamination": "auto", "random_state": 42}


def f1(alerts: set, truth: set) -> float:
    tp = len(alerts & truth)
    if not alerts or not truth or not tp:
        return 0.0
    p, r = tp / len(alerts), tp / len(truth)
    return 2 * p * r / (p + r)


def run(docs: pd.DataFrame, labels: pd.DataFrame) -> tuple:
    """Returns (docs with if_score / if_alert, info dict)."""
    train = docs["period"] < DEV_START
    dev = (docs["period"] >= DEV_START) & (docs["period"] < TEST_START)
    stats = ft.fit_account_stats(docs, train)
    x = ft.make_features(docs, stats)
    model = IsolationForest(**PARAMS).fit(x[train])
    score = -model.score_samples(x)                     # higher = more anomalous
    lab = ae.doc_labels(labels)
    truth = set(lab.loc[lab["defect_type"].isin(TARGET_DEFECTS), "doc_id"])
    dev_scores = pd.Series(score[dev.to_numpy()], index=docs.loc[dev, "doc_id"])
    dev_truth = truth & set(dev_scores.index)
    tried = {}
    for rate in RATES:
        thr = dev_scores.quantile(1 - rate)
        tried[rate] = f1(set(dev_scores.index[dev_scores >= thr]), dev_truth)
    best = max(tried, key=tried.get)
    threshold = float(dev_scores.quantile(1 - best))
    out = docs.copy()
    out["if_score"], out["if_alert"] = score, score >= threshold
    info = {"model_name": "isolation_forest_docs", "params": {**PARAMS, "features": ft.FEATURES},
            "dev_f1_by_alert_rate": tried, "chosen_alert_rate": best, "score_threshold": threshold,
            "train_docs": int(train.sum()), "dev_docs": int(dev.sum()), "test_docs": int((docs["period"] >= TEST_START).sum())}
    return out, info


def load_csv(data: Path) -> tuple:
    gl = pd.read_csv(data / "fct_gl_entry.csv", parse_dates=["posting_ts"])
    ap = pd.read_csv(data / "fct_ap_invoice.csv")
    acct = pd.read_csv(data / "dim_account.csv")
    labels = pd.read_csv(data / "anomaly_labels.csv", dtype=str)
    return ft.build_docs(gl, ap, acct), labels


def main():
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("--data", default="data/generated")
    args = ap_.parse_args()
    docs, labels = load_csv(Path(args.data))
    scored, info = run(docs, labels)
    res = ae.evaluate(scored, labels, {"iforest": set(scored.loc[scored["if_alert"], "doc_id"])}, TEST_START)
    print(json.dumps({k: v for k, v in info.items() if k != "params"}, indent=2))
    print(res.round(3).to_string(index=False))


if __name__ == "__main__":
    np.random.seed(42)
    main()
