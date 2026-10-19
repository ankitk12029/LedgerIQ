-- LedgerIQ Phase 5a: forecasting inputs, result tables and shared EVAL tables. Run by ml/run_snowflake_ml.py (LIQ_DEV).
-- One FORECAST model per backtest origin is created by the runner because the training view moves with the origin:
--   CREATE OR REPLACE SNOWFLAKE.ML.FORECAST ML.SPEND_FORECAST_<YYYY_MM>(
--     INPUT_DATA => SYSTEM$REFERENCE('VIEW', 'ML.V_SPEND_TRAIN_<YYYY_MM>'),
--     SERIES_COLNAME => 'SERIES', TIMESTAMP_COLNAME => 'TS', TARGET_COLNAME => 'Y');
--   CALL ML.SPEND_FORECAST_<YYYY_MM>!FORECAST(FORECASTING_PERIODS => 3, CONFIG_OBJECT => {'prediction_interval': 0.9});
USE ROLE LIQ_DEV;
USE WAREHOUSE LIQ_WH;
USE DATABASE LEDGERIQ;

-- monthly spend per cost center (series = cost center id)
CREATE OR REPLACE VIEW ML.V_SPEND_SERIES AS
SELECT cost_center_id::VARCHAR AS series, month_start::TIMESTAMP_NTZ AS ts, total_spend::FLOAT AS y
FROM MARTS.FCT_SPEND_BY_COST_CENTER;

CREATE TABLE IF NOT EXISTS ML.FORECAST_BACKTEST (
  origin_period VARCHAR, series VARCHAR, ts TIMESTAMP_NTZ,
  forecast FLOAT, lower_bound FLOAT, upper_bound FLOAT,
  model_name VARCHAR, created_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

-- shared evaluation tables (spec Phases 5 and 8)
CREATE TABLE IF NOT EXISTS EVAL.MODEL_VERSIONS (
  model_name VARCHAR, model_version VARCHAR, git_sha VARCHAR, trained_at TIMESTAMP_NTZ,
  params VARIANT, metrics VARIANT
);
CREATE TABLE IF NOT EXISTS EVAL.EVAL_RUNS (
  run_id VARCHAR, metric_name VARCHAR, value FLOAT, git_sha VARCHAR,
  ts TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);
