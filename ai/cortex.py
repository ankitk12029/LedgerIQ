"""Thin wrappers around the Snowflake Cortex SQL functions used by LedgerIQ (take an open connector cursor)."""
from __future__ import annotations

import json
import os

DEFAULT_MODEL = os.environ.get("LIQ_COMPLETE_MODEL", "llama3.1-8b")
SEARCH_SERVICE = "LEDGERIQ.AI.FILINGS_SEARCH"
COLUMNS = ["chunk_id", "chunk_text", "company", "fiscal_year", "section"]


def complete(cur, prompt: str, model: str = DEFAULT_MODEL, max_tokens: int = 400) -> dict:
    """Deterministic (temperature 0) chat completion. Returns text and token counts."""
    cur.execute("SELECT SNOWFLAKE.CORTEX.COMPLETE(%s, PARSE_JSON(%s), PARSE_JSON(%s))",
                (model, json.dumps([{"role": "user", "content": prompt}]), json.dumps({"temperature": 0, "max_tokens": max_tokens})))
    j = json.loads(cur.fetchone()[0])
    usage = j.get("usage", {})
    return {"text": j["choices"][0]["messages"].strip(), "input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")}


def search(cur, question: str, k: int = 5, company: str | None = None, fiscal_year: int | None = None, section: str | None = None) -> list:
    filters = [{"@eq": {key: str(val)}} for key, val in (("company", company), ("fiscal_year", fiscal_year), ("section", section)) if val]
    payload = {"query": question, "columns": COLUMNS, "limit": k}
    if filters:
        payload["filter"] = filters[0] if len(filters) == 1 else {"@and": filters}
    cur.execute("SELECT SNOWFLAKE.CORTEX.SEARCH_PREVIEW(%s, %s)", (SEARCH_SERVICE, json.dumps(payload)))
    return json.loads(cur.fetchone()[0])["results"]


def classify_text(cur, text: str, categories: list) -> str:
    cats = ", ".join("'" + c.replace("'", "") + "'" for c in categories)      # constants, not user input
    cur.execute(f"SELECT SNOWFLAKE.CORTEX.CLASSIFY_TEXT(%s, ARRAY_CONSTRUCT({cats}))", (text,))
    return json.loads(cur.fetchone()[0])["label"]


def summarize(cur, text: str) -> str:
    cur.execute("SELECT SNOWFLAKE.CORTEX.SUMMARIZE(%s)", (text,))
    return cur.fetchone()[0].strip()
