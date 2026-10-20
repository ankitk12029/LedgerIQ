"""Guardrails that run AFTER the LLM: numbers must come from the computed facts, answers must cite what was retrieved.

The model never does arithmetic. If it writes a number that is not in the facts (within rounding), the commentary is
rejected and flagged for a human instead of being shown as a draft.
"""
from __future__ import annotations

import re

# a number not glued to letters or hyphens (skips FY2025, V0141, AP-0031894, 2025-11), optional $ and unit suffix
NUMBER = re.compile(r"(?<![\w.\-])(\$?)(\d[\d,]*)(\.\d+)?\s*(%|thousand|million|billion|[kKmMbB](?![a-zA-Z]))?")
SUFFIX = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9}
IGNORE_KEYS = {"account_id", "cost_center_id", "period", "fiscal_year", "fiscal_quarter", "fiscal_month"}
CITATION = re.compile(r"\[([A-Z]+-\d{4}-[0-9A-Z]+-\d{4})\]")
DECLINE = "CANNOT_FIND"


def parse_numbers(text: str) -> list:
    """Returns [(value, half_unit, raw)] where half_unit is the rounding tolerance implied by how the number was written."""
    out = []
    for m in NUMBER.finditer(text):
        dollar, whole, frac, suffix = m.groups()
        num = float((whole.replace(",", "")) + (frac or ""))
        if not dollar and not frac and not suffix and 1900 <= num <= 2100:
            continue                                                # a year
        mult = SUFFIX.get((suffix or "").lower(), 1.0) if suffix != "%" else 1.0
        decimals = len(frac) - 1 if frac else 0
        out.append((num * mult, 0.5 * (10 ** -decimals) * mult, m.group(0).strip()))
    return out


def fact_numbers(facts) -> list:
    """All numeric leaves of the facts (and their absolute values), skipping identifiers."""
    vals = []

    def walk(x, key=""):
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, k)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v, key)
        elif isinstance(x, bool) or key in IGNORE_KEYS:
            return
        elif isinstance(x, (int, float)):
            vals.extend([float(x), abs(float(x))])
    walk(facts)
    return vals


def fact_strings(facts) -> list:
    """Text values in the facts (vendor names, account names, invoice ids). Digits inside them are labels, not figures."""
    out = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
        elif isinstance(x, str) and any(ch.isdigit() for ch in x):
            out.append(x)
    walk(facts)
    return sorted(set(out), key=len, reverse=True)


def check_numbers(text: str, facts) -> tuple:
    """(passed, unsupported). Every number in `text` must match a fact within its own rounding (plus 0.5% relative)."""
    support = fact_numbers(facts)
    for label in fact_strings(facts):
        text = text.replace(label, " ")
    bad = []
    for value, half, raw in parse_numbers(text):
        if not any(abs(value - f) <= max(half, 0.005 * abs(f)) + 1e-9 for f in support):
            bad.append(raw)
    return (not bad, bad)


def parse_answer(text: str, retrieved_ids: list) -> dict:
    """Splits a RAG answer into decline flag and citations; flags citations that were not actually retrieved."""
    cited = CITATION.findall(text)
    return {"declined": DECLINE in text, "cited": cited, "cited_valid": [c for c in cited if c in set(retrieved_ids)],
            "has_invalid_citation": any(c not in set(retrieved_ids) for c in cited)}


PREAMBLE = re.compile(r"^\s*(here is|here's|here are)[^\n]*:\s*\n+", re.I)


def strip_preamble(text: str) -> str:
    return PREAMBLE.sub("", text, count=1).strip()


def check_direction(text: str, direction: str) -> bool:
    """The text must use the right word: 'unfavorable' for unfavorable variances, 'favorable' (and not 'unfavorable') otherwise."""
    low = text.lower().replace("unfavourable", "unfavorable").replace("favourable", "favorable")
    if direction == "unfavorable":
        return "unfavorable" in low
    return "favorable" in low and "unfavorable" not in low
