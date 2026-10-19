-- LedgerIQ Phase 5b: anomaly detection inputs and result table. Run by ml/run_snowflake_ml.py (LIQ_DEV).
-- Series = expense account, one value per day (zero-filled so the series is regular).
-- Train: before 2025-10-01.  Test (evaluation window): 2025-10-01 onward.  The model never sees labels.
--   CREATE OR REPLACE SNOWFLAKE.ML.ANOMALY_DETECTION ML.LEDGER_ANOMALY(
--     INPUT_DATA => SYSTEM$REFERENCE('VIEW', 'ML.V_ANOMALY_TRAIN'),
--     SERIES_COLNAME => 'ACCOUNT_ID', TIMESTAMP_COLNAME => 'TS', TARGET_COLNAME => 'DAILY_AMOUNT', LABEL_COLNAME => '');
--   CALL ML.LEDGER_ANOMALY!DETECT_ANOMALIES(INPUT_DATA => SYSTEM$REFERENCE('VIEW', 'ML.V_ANOMALY_TEST'),
--     SERIES_COLNAME => 'ACCOUNT_ID', TIMESTAMP_COLNAME => 'TS', TARGET_COLNAME => 'DAILY_AMOUNT',
--     CONFIG_OBJECT => {'prediction_interval': 0.99});
USE ROLE LIQ_DEV;
USE WAREHOUSE LIQ_WH;
USE DATABASE LEDGERIQ;

CREATE OR REPLACE VIEW ML.V_DAILY_ACCOUNT_AMOUNT AS
WITH bounds AS (
  SELECT MIN(period_start) AS d0, MAX(period_end) AS d1 FROM MARTS.DIM_PERIOD
),
days AS (
  SELECT DATEADD('day', n, b.d0) AS d
  FROM (SELECT ROW_NUMBER() OVER (ORDER BY SEQ4()) - 1 AS n FROM TABLE(GENERATOR(ROWCOUNT => 1300))) g
  CROSS JOIN bounds b
  WHERE DATEADD('day', n, b.d0) <= b.d1
),
accts AS (
  SELECT account_id FROM MARTS.DIM_ACCOUNT WHERE account_type = 'expense'
),
amounts AS (
  SELECT account_id, CAST(posting_ts AS DATE) AS d, SUM(debit - credit) AS amt
  FROM STAGING.STG_GL_ENTRY
  GROUP BY account_id, CAST(posting_ts AS DATE)
)
SELECT a.account_id::VARCHAR AS account_id, days.d::TIMESTAMP_NTZ AS ts, COALESCE(x.amt, 0)::FLOAT AS daily_amount
FROM days CROSS JOIN accts a
LEFT JOIN amounts x ON x.account_id = a.account_id AND x.d = days.d;

CREATE OR REPLACE VIEW ML.V_ANOMALY_TRAIN AS
SELECT * FROM ML.V_DAILY_ACCOUNT_AMOUNT WHERE ts < '2025-10-01'::TIMESTAMP_NTZ;

CREATE OR REPLACE VIEW ML.V_ANOMALY_TEST AS
SELECT * FROM ML.V_DAILY_ACCOUNT_AMOUNT WHERE ts >= '2025-10-01'::TIMESTAMP_NTZ;

CREATE TABLE IF NOT EXISTS ML.ANOMALY_RESULTS (
  series VARCHAR, ts TIMESTAMP_NTZ, y FLOAT, forecast FLOAT, lower_bound FLOAT, upper_bound FLOAT,
  is_anomaly BOOLEAN, percentile FLOAT, distance FLOAT, created_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);
