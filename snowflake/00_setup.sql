-- LedgerIQ: Finance Analytics & AI on Snowflake. All data is synthetic or public SEC data.
-- Run once as ACCOUNTADMIN in a Snowsight worksheet. Names follow docs/design.md.
USE ROLE ACCOUNTADMIN;

-- ---------- cost guardrails first: a small warehouse and a hard credit cap
CREATE WAREHOUSE IF NOT EXISTS LIQ_WH
  WITH WAREHOUSE_SIZE = 'XSMALL' AUTO_SUSPEND = 60 AUTO_RESUME = TRUE INITIALLY_SUSPENDED = TRUE;

CREATE RESOURCE MONITOR IF NOT EXISTS LIQ_RM WITH CREDIT_QUOTA = 25
  TRIGGERS ON 80 PERCENT DO NOTIFY
           ON 100 PERCENT DO SUSPEND;
ALTER WAREHOUSE LIQ_WH SET RESOURCE_MONITOR = LIQ_RM;

-- ---------- database and layers
CREATE DATABASE IF NOT EXISTS LEDGERIQ;
CREATE SCHEMA IF NOT EXISTS LEDGERIQ.RAW;           -- files as loaded, no transformation
CREATE SCHEMA IF NOT EXISTS LEDGERIQ.STAGING;       -- typed, renamed
CREATE SCHEMA IF NOT EXISTS LEDGERIQ.INTERMEDIATE;  -- joins and reconciliation
CREATE SCHEMA IF NOT EXISTS LEDGERIQ.MARTS;         -- facts, dims, KPIs
CREATE SCHEMA IF NOT EXISTS LEDGERIQ.ML;            -- model inputs and outputs
CREATE SCHEMA IF NOT EXISTS LEDGERIQ.AI;            -- Cortex results, RAG logs
CREATE SCHEMA IF NOT EXISTS LEDGERIQ.EVAL;          -- ground-truth labels, test failures, eval runs

-- ---------- roles
CREATE ROLE IF NOT EXISTS LIQ_DEV;         -- builds and runs pipelines
CREATE ROLE IF NOT EXISTS LIQ_ANALYST;     -- reads marts only
CREATE ROLE IF NOT EXISTS LIQ_CONTROLLER;  -- analyst plus the anomaly review queue
GRANT ROLE LIQ_ANALYST TO ROLE LIQ_CONTROLLER;
-- Custom roles sit under SYSADMIN so admins can see (and fix) objects the pipeline roles create.
GRANT ROLE LIQ_DEV TO ROLE SYSADMIN;
GRANT ROLE LIQ_CONTROLLER TO ROLE SYSADMIN;   -- also covers LIQ_ANALYST, which LIQ_CONTROLLER inherits

GRANT USAGE ON WAREHOUSE LIQ_WH TO ROLE LIQ_DEV;
GRANT USAGE ON WAREHOUSE LIQ_WH TO ROLE LIQ_ANALYST;
GRANT ALL ON DATABASE LEDGERIQ TO ROLE LIQ_DEV;
GRANT ALL ON ALL SCHEMAS IN DATABASE LEDGERIQ TO ROLE LIQ_DEV;
GRANT ALL ON FUTURE SCHEMAS IN DATABASE LEDGERIQ TO ROLE LIQ_DEV;
GRANT CREATE SCHEMA ON DATABASE LEDGERIQ TO ROLE LIQ_DEV;   -- CI creates and drops a schema per run

GRANT USAGE ON DATABASE LEDGERIQ TO ROLE LIQ_ANALYST;
GRANT USAGE ON SCHEMA LEDGERIQ.MARTS TO ROLE LIQ_ANALYST;
GRANT SELECT ON ALL TABLES IN SCHEMA LEDGERIQ.MARTS TO ROLE LIQ_ANALYST;
GRANT SELECT ON FUTURE TABLES IN SCHEMA LEDGERIQ.MARTS TO ROLE LIQ_ANALYST;
GRANT SELECT ON ALL VIEWS IN SCHEMA LEDGERIQ.MARTS TO ROLE LIQ_ANALYST;
GRANT SELECT ON FUTURE VIEWS IN SCHEMA LEDGERIQ.MARTS TO ROLE LIQ_ANALYST;
-- RAW, EVAL (ground-truth labels) and ML internals are deliberately NOT visible to analysts.

-- ---------- service user for dbt, CI and the loader (key-pair auth, no password)
-- Generate a key pair locally first (see README), then paste the PUBLIC key body below:
--   openssl genrsa 2048 | openssl pkcs8 -topk8 -inform PEM -out liq_ci_key.p8 -nocrypt
--   openssl rsa -in liq_ci_key.p8 -pubout -out liq_ci_key.pub
CREATE USER IF NOT EXISTS LIQ_CI
  TYPE = SERVICE
  DEFAULT_ROLE = LIQ_DEV
  DEFAULT_WAREHOUSE = LIQ_WH
  DEFAULT_NAMESPACE = LEDGERIQ.RAW;
-- ALTER USER LIQ_CI SET RSA_PUBLIC_KEY = '<paste public key body, no header/footer lines>';
GRANT ROLE LIQ_DEV TO USER LIQ_CI;
