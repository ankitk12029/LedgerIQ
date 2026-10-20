"""Route financial-figure questions to the structured SEC facts (exact, auditable); everything else goes to RAG.

A figure question names a company, a fiscal year and a metric. The answer is a lookup in STAGING.STG_SEC_FACTS and the
"citation" is the XBRL tag and filing accession number. If the company did not report that line (MCD cost of revenue,
NKE operating income) or the year is not in the data, the assistant declines instead of guessing.
"""
from __future__ import annotations

import pandas as pd
import retrieve

ROUTER_VERSION = "sql-router-v1"
METRICS = [  # (metric key, phrases that signal it, wording used in the answer); order matters (most specific first)
    ("cost_of_revenue", ["cost of revenue", "cost of sales", "cost of goods"], "cost of revenue"),
    ("operating_income", ["operating income", "operating profit"], "operating income"),
    ("net_income", ["net income", "net earnings"], "net income"),
    ("liabilities", ["total liabilities", "liabilities"], "total liabilities"),
    ("assets", ["total assets"], "total assets"),
    ("revenue", ["total revenue", "revenue", "net sales"], "total revenue"),
]
NAMES = {"ISRG": "Intuitive Surgical", "NKE": "Nike", "MCD": "McDonald's", "MDT": "Medtronic", "ABT": "Abbott"}
DECLINE = "CANNOT_FIND"


def parse_metric(question: str):
    low = question.lower()
    return next(((k, w) for k, phrases, w in METRICS if any(p in low for p in phrases)), None)


def try_answer(facts: pd.DataFrame, question: str):
    """None if this is not a figure question (use RAG). Otherwise {answer, declined, cited_valid, route}."""
    f = retrieve.infer_filters(question)
    m = parse_metric(question)
    if not (f["company"] and f["fiscal_year"] and m):
        return None
    metric, wording = m
    hit = facts[(facts["company"] == f["company"]) & (facts["fiscal_year"] == f["fiscal_year"]) & (facts["metric"] == metric)]
    base = {"route": "sql", "chunk_text": {}, "retrieved": [], "has_invalid_citation": False}
    if hit.empty:
        return {**base, "answer": DECLINE, "declined": True, "cited": [], "cited_valid": []}
    r = hit.iloc[0]
    fid = f"FACT:{r['company']}-{int(r['fiscal_year'])}-{metric}"
    derived = str(r["tag"]).startswith("derived")
    src = f"derived from SEC XBRL ({r['tag'][8:]})" if derived else f"SEC XBRL {r['tag']}, filing {r['accession']}"
    name = NAMES[r["company"]]
    possessive = name if name.endswith("'s") else f"{name}'s"
    ans = (f"{possessive} {wording} for fiscal year {int(r['fiscal_year'])} was ${r['value'] / 1e9:,.2f} billion "
           f"(${r['value']:,.0f}); source: {src} [{fid}].")
    return {**base, "answer": ans, "declined": False, "cited": [fid], "cited_valid": [fid]}
