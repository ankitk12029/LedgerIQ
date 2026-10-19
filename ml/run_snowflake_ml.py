"""Run Phase 5 on Snowflake: rolling-origin forecast backtest and anomaly detection, then score everything.

  python ml/run_snowflake_ml.py forecast     # 6 FORECAST models (one per origin), metrics vs naive / seasonal naive / owner
  python ml/run_snowflake_ml.py anomaly      # ANOMALY_DETECTION + IsolationForest + dbt rules, evaluated against seeded labels
  python ml/run_snowflake_ml.py all

Connection comes from the same SNOWFLAKE_* environment variables as ingest/load_to_snowflake.py. Results are written to
eval/results/*.csv, to the ML / EVAL schemas, and key numbers to EVAL.EVAL_RUNS. Nothing is invented: every number comes
from comparing model output with the data and the ground-truth labels.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import uuid
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml"))
sys.path.insert(0, str(ROOT / "ingest"))
import anomaly_eval as ae  # noqa: E402
import features as ft  # noqa: E402
import forecast_metrics as fm  # noqa: E402
import load_to_snowflake as ls  # noqa: E402
import train_isolation_forest as tif  # noqa: E402

DB = "LEDGERIQ"
ORIGINS = ["2024-10", "2025-01", "2025-04", "2025-07", "2025-10", "2026-01"]   # last origin = the 3-month holdout
HOLDOUT = ORIGINS[-1]
RESULTS = ROOT / "eval" / "results"


def git_sha() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip() or "unknown"


def run_sql_file(con, name: str) -> None:
    for cur in con.execute_string((ROOT / "snowflake" / name).read_text()):
        cur.close()


def query(con, sql: str) -> pd.DataFrame:
    df = con.cursor().execute(sql).fetch_pandas_all()
    df.columns = [c.lower() for c in df.columns]
    return df


def save(con, df: pd.DataFrame, schema: str, table: str, csv: str) -> None:
    from snowflake.connector.pandas_tools import write_pandas
    RESULTS.mkdir(parents=True, exist_ok=True)
    df.to_csv(RESULTS / csv, index=False)
    out = df.copy()
    out.columns = [c.upper() for c in out.columns]
    write_pandas(con, out, table, database=DB, schema=schema, auto_create_table=True, overwrite=True, quote_identifiers=False)


def log_metrics(con, run_id: str, rows: dict) -> None:
    sha = git_sha()
    con.cursor().executemany(
        "INSERT INTO EVAL.EVAL_RUNS (run_id, metric_name, value, git_sha) VALUES (%s, %s, %s, %s)",
        [(run_id, k, float(v), sha) for k, v in rows.items() if v is not None and v == v])


def log_model(con, name: str, version: str, params: dict, metrics: dict) -> None:
    metrics = {k: v for k, v in metrics.items() if v is not None and v == v}   # PARSE_JSON rejects NaN
    con.cursor().execute(
        "INSERT INTO EVAL.MODEL_VERSIONS (model_name, model_version, git_sha, trained_at, params, metrics) "
        "SELECT %s, %s, %s, CURRENT_TIMESTAMP(), PARSE_JSON(%s), PARSE_JSON(%s)",
        (name, version, git_sha(), json.dumps(params), json.dumps(metrics, default=float)))


# ------------------------------------------------------------------ forecast
def forecast(con, reuse: bool = False) -> None:
    run_sql_file(con, "03_ml_forecast.sql")
    cur = con.cursor()
    if not reuse:
        cur.execute("DELETE FROM ML.FORECAST_BACKTEST")
    for origin in [] if reuse else ORIGINS:
        tag = origin.replace("-", "_")
        model = f"ML.SPEND_FORECAST_{tag}"
        print("forecast origin", origin)
        cur.execute(f"CREATE OR REPLACE VIEW ML.V_SPEND_TRAIN_{tag} AS SELECT series, ts, y FROM ML.V_SPEND_SERIES "
                    f"WHERE ts < '{origin}-01'::TIMESTAMP_NTZ")
        cur.execute(f"CREATE OR REPLACE SNOWFLAKE.ML.FORECAST {model}(INPUT_DATA => SYSTEM$REFERENCE('VIEW', 'ML.V_SPEND_TRAIN_{tag}'), "
                    "SERIES_COLNAME => 'SERIES', TIMESTAMP_COLNAME => 'TS', TARGET_COLNAME => 'Y')")
        cur.execute(f"CALL {model}!FORECAST(FORECASTING_PERIODS => 3, CONFIG_OBJECT => {{'prediction_interval': 0.9}})")
        cur.execute("INSERT INTO ML.FORECAST_BACKTEST (origin_period, series, ts, forecast, lower_bound, upper_bound, model_name) "
                    f"SELECT '{origin}', TRIM(SERIES::VARCHAR, '\"'), TS, FORECAST, LOWER_BOUND, UPPER_BOUND, '{model}' "
                    "FROM TABLE(RESULT_SCAN(LAST_QUERY_ID()))")
    ml = query(con, "SELECT origin_period, series AS cost_center_id, TO_CHAR(ts, 'YYYY-MM') AS target_period, forecast, "
                    "lower_bound AS lower, upper_bound AS upper FROM ML.FORECAST_BACKTEST")
    actuals = query(con, "SELECT period, cost_center_id, total_spend AS spend FROM MARTS.FCT_SPEND_BY_COST_CENTER")
    owner = query(con, "SELECT origin_period, target_period, cost_center_id, owner_forecast FROM STAGING.STG_FORECAST_SUBMISSION")
    for df, cols in ((ml, ["forecast", "lower", "upper"]), (actuals, ["spend"]), (owner, ["owner_forecast"])):
        df[cols] = df[cols].astype(float)
    comp = fm.build_comparison(actuals, ml, owner)
    report = fm.full_report(comp, HOLDOUT)
    by_origin = fm.rolling_origin_wins(comp).reset_index().rename(columns={"group_name": "origin_period"})
    save(con, report, "EVAL", "FORECAST_METRICS", "forecast_metrics.csv")
    save(con, by_origin, "EVAL", "FORECAST_MAPE_BY_ORIGIN", "forecast_mape_by_origin.csv")
    comp.to_csv(RESULTS / "forecast_comparison.csv", index=False)
    run_id = str(uuid.uuid4())
    key = {}
    for r in report[report["scope"].isin(["all", "holdout"])].itertuples():
        for metric in ("mape", "wape", "bias"):
            key[f"forecast_{metric}__{r.scope}__{r.method}"] = getattr(r, metric)
        key[f"forecast_mape_improvement_vs_naive__{r.scope}__{r.method}"] = r.mape_improvement_vs_naive
        if r.method == "ml":
            key[f"forecast_interval_coverage__{r.scope}"] = r.interval_coverage
    log_metrics(con, run_id, key)
    log_model(con, "snowflake_ml_forecast", "+".join(ORIGINS), {"origins": ORIGINS, "horizon_months": 3, "prediction_interval": 0.9},
              {k: v for k, v in key.items() if "__all__" in k or "__holdout__" in k})
    print(report[report["scope"].isin(["all", "holdout"])].round(3).to_string(index=False))
    print(by_origin.round(3).to_string(index=False))


# ------------------------------------------------------------------ anomaly
def train_and_detect(cur) -> None:
    cur.execute("DELETE FROM ML.ANOMALY_RESULTS")
    cur.execute("CREATE OR REPLACE SNOWFLAKE.ML.ANOMALY_DETECTION ML.LEDGER_ANOMALY(INPUT_DATA => SYSTEM$REFERENCE('VIEW', 'ML.V_ANOMALY_TRAIN'), "
                "SERIES_COLNAME => 'ACCOUNT_ID', TIMESTAMP_COLNAME => 'TS', TARGET_COLNAME => 'DAILY_AMOUNT', LABEL_COLNAME => '')")
    cur.execute("CALL ML.LEDGER_ANOMALY!DETECT_ANOMALIES(INPUT_DATA => SYSTEM$REFERENCE('VIEW', 'ML.V_ANOMALY_TEST'), "
                "SERIES_COLNAME => 'ACCOUNT_ID', TIMESTAMP_COLNAME => 'TS', TARGET_COLNAME => 'DAILY_AMOUNT', "
                "CONFIG_OBJECT => {'prediction_interval': 0.99})")
    cur.execute("INSERT INTO ML.ANOMALY_RESULTS (series, ts, y, forecast, lower_bound, upper_bound, is_anomaly, percentile, distance) "
                "SELECT TRIM(SERIES::VARCHAR, '\"'), TS, Y, FORECAST, LOWER_BOUND, UPPER_BOUND, IS_ANOMALY, PERCENTILE, DISTANCE "
                "FROM TABLE(RESULT_SCAN(LAST_QUERY_ID()))")



def anomaly(con, reuse: bool = False) -> None:
    run_sql_file(con, "04_ml_anomaly.sql")
    if not reuse:
        train_and_detect(con.cursor())

    gl = query(con, "SELECT entry_id, posting_ts, period, account_id, cost_center_id, debit, credit, source_doc_id, source_system FROM STAGING.STG_GL_ENTRY")
    ap = query(con, "SELECT invoice_id, vendor_id FROM STAGING.STG_AP_INVOICE")
    acct = query(con, "SELECT account_id, account_type FROM STAGING.STG_ACCOUNT")
    for c in ("debit", "credit"):
        gl[c] = gl[c].astype(float)
    labels = query(con, "SELECT defect_type, source_doc_id FROM EVAL.ANOMALY_LABELS")
    docs = ft.build_docs(gl, ap, acct)

    scored, info = tif.run(docs, labels)
    save(con, scored[["doc_id", "if_score", "if_alert"]], "ML", "ROW_ANOMALY_SCORES", "if_scores.csv")

    def ids(sql: str) -> set:
        return set(query(con, sql).iloc[:, 0])
    alerts = {
        "rule_ap_gl_mismatch": ids("SELECT DISTINCT invoice_id FROM EVAL.ASSERT_AP_AMOUNT_MATCHES_GL"),
        "rule_late_posting": ids("SELECT DISTINCT source_doc_id FROM EVAL.ASSERT_NO_POSTING_AFTER_CLOSE"),
        "rule_missing_cost_center": ids("SELECT DISTINCT source_doc_id FROM EVAL.ASSERT_EXPENSE_LINES_HAVE_COST_CENTER"),
        "rule_duplicate": ids("SELECT DISTINCT invoice_id FROM EVAL.ASSERT_NO_DUPLICATE_VENDOR_AMOUNT_WINDOW"),
        "iforest": set(scored.loc[scored["if_alert"], "doc_id"]),
    }
    res = query(con, "SELECT series AS account_id, ts, is_anomaly FROM ML.ANOMALY_RESULTS")
    flagged = res[res["is_anomaly"]].assign(account_id=lambda d: d["account_id"].astype(int), doc_date=lambda d: pd.to_datetime(d["ts"]).dt.normalize())
    on_flagged_day = docs.merge(flagged[["account_id", "doc_date"]].drop_duplicates(), on=["account_id", "doc_date"])
    alerts["ts_anomaly"] = set(on_flagged_day["doc_id"])
    rules = [m for m in alerts if m.startswith("rule_")]
    combos = {"rules_combined": rules, "ml_combined": ["ts_anomaly", "iforest"], "rules_plus_iforest": [*rules, "iforest"],
              "all_combined": list(alerts)}
    metrics = ae.evaluate(docs, labels, alerts, tif.TEST_START, combos)
    day = pd.DataFrame([ae.ts_day_metrics(docs, labels, flagged, tif.TEST_START)])
    save(con, metrics, "EVAL", "ANOMALY_METRICS", "anomaly_metrics.csv")
    save(con, day, "EVAL", "ANOMALY_TS_DAY_METRICS", "anomaly_ts_day_metrics.csv")

    run_id, key = str(uuid.uuid4()), {}
    for r in metrics.itertuples():
        key[f"anomaly_recall__{r.method}__{r.defect_type}"] = r.recall
        if r.defect_type == "ALL":
            key[f"anomaly_precision__{r.method}"] = r.precision
            key[f"anomaly_alerts__{r.method}"] = r.alerts
    key["anomaly_ts_day_precision__amount_outlier"] = day["precision"].iloc[0]
    key["anomaly_ts_day_recall__amount_outlier"] = day["recall"].iloc[0]
    log_metrics(con, run_id, key)
    log_model(con, info["model_name"], f"{git_sha()[:8]}", info["params"], {k: v for k, v in key.items() if "iforest" in k})
    log_model(con, "snowflake_ml_anomaly_detection", "ml.ledger_anomaly", {"prediction_interval": 0.99, "train_before": "2025-10-01"},
              {k: v for k, v in key.items() if "ts_" in k})
    show = metrics[metrics["defect_type"].isin(["ALL", "amount_outlier", "round_number_pattern"]) | metrics["method"].str.startswith("rule_")]
    print(json.dumps({k: v for k, v in info.items() if k != "params"}, indent=2, default=float))
    print(show.round(3).to_string(index=False))
    print(day.round(3).to_string(index=False))


def main():
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("step", choices=["forecast", "anomaly", "all"])
    ap_.add_argument("--reuse", action="store_true", help="reuse stored forecasts / anomaly detections instead of retraining the Snowflake models")
    args = ap_.parse_args()
    con = ls.connect()
    try:
        con.cursor().execute(f"USE DATABASE {DB}")
        if args.step in ("forecast", "all"):
            forecast(con, args.reuse)
        if args.step in ("anomaly", "all"):
            anomaly(con, args.reuse)
    finally:
        con.close()


if __name__ == "__main__":
    main()
