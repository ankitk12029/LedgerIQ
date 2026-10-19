-- LedgerIQ Phase 6b: Cortex Search over the 10-K chunks. Run once by ai/run_cortex.py setup (LIQ_DEV).
-- A plain table is the search source (a view over RAW would need change tracking on the base table).
USE ROLE LIQ_DEV;
USE WAREHOUSE LIQ_WH;
USE DATABASE LEDGERIQ;

CREATE OR REPLACE TABLE AI.FILING_CHUNKS_SRC AS
SELECT chunk_id, chunk_text, company, fiscal_year::VARCHAR AS fiscal_year, section
FROM STAGING.STG_FILING_CHUNKS;

CREATE OR REPLACE CORTEX SEARCH SERVICE AI.FILINGS_SEARCH
  ON chunk_text
  ATTRIBUTES company, fiscal_year, section
  WAREHOUSE = LIQ_WH
  TARGET_LAG = '1 day'
AS (
  SELECT chunk_id, chunk_text, company, fiscal_year, section FROM AI.FILING_CHUNKS_SRC
);
