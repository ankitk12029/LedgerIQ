-- LedgerIQ Phase 6: tables for Cortex outputs, RAG logging and variance commentary. Run by ai/run_cortex.py setup (LIQ_DEV).
USE ROLE LIQ_DEV;
USE WAREHOUSE LIQ_WH;
USE DATABASE LEDGERIQ;

-- cached Cortex results on filings (classification of risk chunks, MD&A summaries); never recomputed unless asked
CREATE TABLE IF NOT EXISTS AI.FILING_INSIGHTS (
  chunk_id VARCHAR, task VARCHAR, result VARCHAR, model VARCHAR,
  created_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

-- every question asked of the filings assistant, with what was retrieved and how it answered
CREATE TABLE IF NOT EXISTS AI.RAG_LOG (
  log_id VARCHAR, asked_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP(), question VARCHAR, filters VARIANT,
  retrieved_chunk_ids VARIANT, answer VARCHAR, cited_chunk_ids VARIANT, declined BOOLEAN,
  latency_ms NUMBER, model VARCHAR, prompt_version VARCHAR, input_tokens NUMBER, output_tokens NUMBER
);

CREATE TABLE IF NOT EXISTS AI.RAG_FEEDBACK (
  log_id VARCHAR, rating VARCHAR, comment VARCHAR, created_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

-- draft variance commentary. status starts as 'draft'; a person approves it. Rejected = failed the number check.
CREATE TABLE IF NOT EXISTS AI.VARIANCE_COMMENTARY (
  unit_id VARCHAR, grain VARCHAR, period VARCHAR, account_id NUMBER, cost_center_id NUMBER,
  facts VARIANT, commentary VARCHAR, number_check_passed BOOLEAN, unsupported_numbers VARIANT,
  model VARCHAR, prompt_version VARCHAR, status VARCHAR, created_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

ALTER TABLE AI.VARIANCE_COMMENTARY ADD COLUMN IF NOT EXISTS direction_check_passed BOOLEAN;

-- text chunks the assistant retrieves from (also the source for Cortex Search on paid accounts)
CREATE OR REPLACE TABLE AI.FILING_CHUNKS_SRC AS
SELECT chunk_id, chunk_text, company, fiscal_year::VARCHAR AS fiscal_year, section
FROM STAGING.STG_FILING_CHUNKS;
