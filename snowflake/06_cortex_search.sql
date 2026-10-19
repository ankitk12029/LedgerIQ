-- LedgerIQ Phase 6b (OPTIONAL, paid accounts only): Cortex Search over the 10-K chunks.
-- Trial accounts block the embedding function it needs (EMBED_TEXT_768), so the default retriever is BM25 (ai/retrieve.py).
-- Run with: python ai/run_cortex.py setup --cortex-search   then   export LIQ_RETRIEVER=cortex
USE ROLE LIQ_DEV;
USE WAREHOUSE LIQ_WH;
USE DATABASE LEDGERIQ;

CREATE OR REPLACE CORTEX SEARCH SERVICE AI.FILINGS_SEARCH
  ON chunk_text
  ATTRIBUTES company, fiscal_year, section
  WAREHOUSE = LIQ_WH
  TARGET_LAG = '1 day'
AS (
  SELECT chunk_id, chunk_text, company, fiscal_year, section FROM AI.FILING_CHUNKS_SRC
);
