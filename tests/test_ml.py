"""Offline tests for the Phase 5 ML code: features, IsolationForest, anomaly scoring and forecast metrics."""
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml"))
import anomaly_eval as ae  # noqa: E402
import features as ft  # noqa: E402
import forecast_metrics as fm  # noqa: E402
import train_isolation_forest as tif  # noqa: E402


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    out = tmp_path_factory.mktemp("gen")
    subprocess.run([sys.executable, str(ROOT / "data_gen" / "generate_ledger.py"), "--out", str(out)], check=True, capture_output=True)
    return out


# ---------------------------------------------------------------- anomaly evaluation arithmetic
def _docs():
    return pd.DataFrame({"doc_id": ["a", "b", "c", "d", "e", "old"], "period": ["2025-11"] * 5 + ["2024-01"],
                         "account_id": [1] * 6, "doc_date": pd.to_datetime(["2025-11-03"] * 5 + ["2024-01-03"])})


def _labels():
    return pd.DataFrame({"defect_type": ["x", "x", "y", "x"], "source_doc_id": ["a", "a", "b", "old"]})   # 'a' labelled twice, 'old' out of window


def test_recall_and_precision_are_computed_per_document_in_window():
    res = ae.evaluate(_docs(), _labels(), {"m": {"a", "c"}}, "2025-10").set_index(["method", "defect_type"])
    assert res.loc[("m", "x"), "labelled_docs"] == 1            # duplicate label rows and out-of-window docs do not count
    assert res.loc[("m", "x"), "recall"] == 1.0
    assert res.loc[("m", "y"), "recall"] == 0.0
    assert res.loc[("m", "ALL"), "precision"] == 0.5            # alerts a (true) and c (false)


def test_combined_methods_are_unions():
    res = ae.evaluate(_docs(), _labels(), {"m1": {"a"}, "m2": {"b"}}, "2025-10", {"both": ["m1", "m2"]}).set_index(["method", "defect_type"])
    assert res.loc[("both", "ALL"), "recall"] == 1.0 and res.loc[("both", "ALL"), "precision"] == 1.0


def test_ts_day_metrics():
    flagged = pd.DataFrame({"account_id": [1, 1], "doc_date": pd.to_datetime(["2025-11-03", "2025-11-09"])})
    m = ae.ts_day_metrics(_docs(), pd.DataFrame({"defect_type": ["amount_outlier"], "source_doc_id": ["a"]}), flagged, "2025-10")
    assert m["true_positive_days"] == 1 and m["precision"] == 0.5 and m["recall"] == 1.0


# ---------------------------------------------------------------- forecast metrics arithmetic
def test_metrics_known_values():
    df = pd.DataFrame({"actual": [100.0, 200.0], "ml": [110.0, 180.0], "naive": [100.0, 100.0], "seasonal_naive": [90.0, 220.0],
                       "owner": [100.0, 200.0], "lower": [90.0, 170.0], "upper": [120.0, 190.0]})
    m = fm.metrics(df).set_index("method")
    assert m.loc["ml", "mape"] == pytest.approx((0.10 + 0.10) / 2)
    assert m.loc["ml", "wape"] == pytest.approx(30 / 300)
    assert m.loc["ml", "bias"] == pytest.approx(-10 / 300)
    assert m.loc["ml", "interval_coverage"] == 0.5
    assert m.loc["owner", "mape"] == 0
    assert fm.improvement(fm.metrics(df)).set_index("method").loc["owner", "mape_improvement_vs_naive"] == pytest.approx(1.0)


def test_comparison_aligns_naive_and_seasonal_naive():
    periods = pd.period_range("2023-04", "2024-12", freq="M").astype(str)
    act = pd.DataFrame({"period": periods, "cost_center_id": 1, "spend": np.arange(len(periods), dtype=float) + 100})
    ml = pd.DataFrame({"origin_period": ["2024-10"], "cost_center_id": [1], "target_period": ["2024-11"], "forecast": [1.0], "lower": [0.0], "upper": [2.0]})
    own = pd.DataFrame({"origin_period": ["2024-10"], "target_period": ["2024-11"], "cost_center_id": [1], "owner_forecast": [2.0]})
    r = fm.build_comparison(act, ml, own).iloc[0]
    spend = act.set_index("period")["spend"]
    assert r["horizon"] == 2
    assert r["naive"] == spend["2024-09"] and r["seasonal_naive"] == spend["2023-11"] and r["actual"] == spend["2024-11"]


# ---------------------------------------------------------------- features and IsolationForest on the real generated data
def test_features_use_training_statistics_only(data):
    from_csv = tif.load_csv(data)
    docs, _ = from_csv
    train = docs["period"] < tif.DEV_START
    stats = ft.fit_account_stats(docs, train)
    x = ft.make_features(docs, stats)
    assert list(x.columns) == ft.FEATURES and not x.isna().any().any()
    # training-window z-scores are centred; evaluation-window ones are not forced to be
    assert abs(x.loc[train, "log_amount_z"].mean()) < 0.1


def test_isolation_forest_beats_random_on_held_out_window(data):
    docs, labels = tif.load_csv(data)
    scored, info = tif.run(docs, labels)
    res = ae.evaluate(scored, labels, {"if": set(scored.loc[scored["if_alert"], "doc_id"])}, tif.TEST_START).set_index("defect_type")
    alert_rate = res.loc["ALL", "alerts"] / (scored["period"] >= tif.TEST_START).sum()
    assert alert_rate < 0.02                                         # a short, reviewable queue
    assert res.loc["amount_outlier", "recall"] > 0.5                 # random alerting would give about 0.005
    assert res.loc["ALL", "precision"] > 0.4
    assert info["chosen_alert_rate"] in tif.RATES


def test_isolation_forest_is_deterministic(data):
    docs, labels = tif.load_csv(data)
    a, _ = tif.run(docs, labels)
    b, _ = tif.run(docs, labels)
    assert (a["if_score"] == b["if_score"]).all()
