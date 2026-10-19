"""Grading for the Phase 6 evaluations: RAG answers, risk-theme classification and variance commentary.

All rules are fixed BEFORE running the models (rubrics below), so results are not tuned to the outputs.
"""
from __future__ import annotations

import re

import guardrails as gr
import pandas as pd


# ---------------------------------------------------------------- RAG
def numeric_match(answer: str, expected: float, rel_tol: float = 0.005) -> bool:
    """True if the answer states `expected`. Numbers written without a unit may be in millions or thousands (10-K tables)."""
    for value, half, _ in gr.parse_numbers(answer):
        for scale in (1.0, 1e6, 1e3):
            v = value * scale
            if abs(v - expected) <= max(half * scale, rel_tol * abs(expected)):
                return True
    return False


def keyword_match(answer: str, keywords: str) -> bool:
    """keywords: groups separated by ';', alternatives within a group by '/'. Every group needs one hit (case-insensitive)."""
    groups = [g.strip() for g in str(keywords).split(";") if g.strip()]
    low = answer.lower()
    return bool(groups) and all(any(alt.strip().lower() in low for alt in g.split("/")) for g in groups)


def value_in_text(value: float, text: str) -> bool:
    """Does a chunk contain the value in a common 10-K format (millions with commas, or billions)?"""
    cands = set()
    for div, nd in ((1e6, 0), (1e6, 1), (1e9, 1), (1e9, 2), (1e3, 0)):
        x = abs(value) / div
        cands.add(f"{x:,.{nd}f}")
        if nd == 0:
            cands.add(f"{x:,.0f}".replace(",", ""))
    return any(re.search(rf"(?<![\d.,]){re.escape(c)}(?![\d,]|\.\d)", text) for c in cands)


def grade_rag(q: pd.Series, res: dict, chunk_text: dict) -> dict:
    """q: one eval question. res: {answer, declined, cited_valid}. chunk_text: chunk_id -> text of retrieved chunks."""
    answerable = q["type"] != "unanswerable"
    if not answerable:
        return {"correct": res["declined"], "citation_ok": None, "answerable": False}
    if res["declined"]:
        return {"correct": False, "citation_ok": False, "answerable": True}
    if q["type"] == "numeric":
        ok = numeric_match(res["answer"], float(q["expected_value"]))
        cite = (res.get("route") == "sql" and bool(res["cited_valid"])) or any(
            value_in_text(float(q["expected_value"]), chunk_text.get(c, "")) for c in res["cited_valid"])
    else:
        ok = keyword_match(res["answer"], q["expected_keywords"])
        cite = any(c == q.get("gold_chunk_id") or keyword_match(chunk_text.get(c, ""), q["expected_keywords"]) for c in res["cited_valid"])
    return {"correct": ok, "citation_ok": bool(ok and cite), "answerable": True}


def rag_summary(graded: pd.DataFrame) -> dict:
    a, u = graded[graded["answerable"]], graded[~graded["answerable"]]
    return {"questions": len(graded), "answerable": len(a), "accuracy": a["correct"].mean() if len(a) else None,
            "correct_with_valid_citation": a["citation_ok"].mean() if len(a) else None,
            "unanswerable": len(u), "correctly_declined": u["correct"].mean() if len(u) else None}


# ---------------------------------------------------------------- classification
def classification_accuracy(pred: pd.DataFrame, gold: pd.DataFrame) -> dict:
    """pred: chunk_id, label.  gold: chunk_id, theme (hand-labelled)."""
    m = gold.dropna(subset=["theme"]).merge(pred, on="chunk_id")
    m["ok"] = m["theme"].str.strip().str.lower() == m["label"].str.strip().str.lower()
    return {"labelled_chunks": len(m), "accuracy": m["ok"].mean() if len(m) else None,
            "by_theme": m.groupby("theme")["ok"].mean().round(3).to_dict()}


# ---------------------------------------------------------------- variance commentary
# Rubric fixed in advance. An event counts as "named" if ANY commentary generated for its rows matches.
RUBRIC = {
    "hiring_surge": r"headcount|hiring|hires|staffing|additional staff|more staff",
    "vendor_price_increase": r"price|pricing|rate increase|higher rates|rate effect",
    "legal_settlement": r"settlement|one-off|one-time|single (large )?(invoice|payment)|large (single )?invoice",
}


def event_rows(events: pd.DataFrame, comm: pd.DataFrame) -> dict:
    """Which commentary rows are 'about' each seeded event (by cost center / account / time), without reading the text."""
    out = {}
    for e in events.itertuples():
        c = comm
        if e.event_type == "hiring_surge":
            m = (c["cost_center_id"] == e.cost_center_id) & (c["account_id"] == e.account_id) & (c["period"] >= str(e.start_date)[:7])
        elif e.event_type == "vendor_price_increase":
            m = (c["account_id"] == e.account_id) & (c["period"] >= str(e.start_date)[:7])
        else:
            m = (c["account_id"] == e.account_id) & (c["period"] == str(e.start_date)[:7])
        out[e.event_id] = c[m]
    return out


def event_recall(events: pd.DataFrame, comm: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for e in events.itertuples():
        sub = event_rows(events[events["event_id"] == e.event_id], comm)[e.event_id]
        pat = re.compile(RUBRIC[e.event_type] + (f"|{e.vendor_id}|Vendor {e.vendor_id[1:]}" if isinstance(e.vendor_id, str) else "")
                         + (f"|{e.affected_invoice_id}" if isinstance(e.affected_invoice_id, str) else ""), re.I)
        hit = sub["commentary"].fillna("").map(lambda t: bool(pat.search(t))) if len(sub) else pd.Series(dtype=bool)
        rows.append({"event_id": e.event_id, "event_type": e.event_type, "commentaries_for_event": len(sub),
                     "commentaries_naming_event": int(hit.sum()), "named": bool(hit.any())})
    return pd.DataFrame(rows)
