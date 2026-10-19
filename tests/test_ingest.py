"""Offline tests for SEC ingest: XBRL fact selection and filing section splitting (no network)."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ingest"))
import chunk_filings as cf  # noqa: E402
import download_sec as ds  # noqa: E402


def _entry(end, val, start=None, filed="2025-02-01"):
    e = {"end": end, "val": val, "form": "10-K", "fp": "FY", "filed": filed, "accn": f"acc-{end}"}
    if start:
        e["start"] = start
    return e


def _tag(entries):
    return {"units": {"USD": entries}}


def test_per_year_tag_fallback_ignores_retired_tag():
    gaap = {
        "CostOfRevenue": _tag([_entry("2016-12-31", 800, "2016-01-01")]),                 # retired tag
        "CostOfGoodsAndServicesSold": _tag([_entry("2023-12-31", 1, "2023-01-01"), _entry("2024-12-31", 2, "2024-01-01"),
                                            _entry("2025-12-31", 3, "2025-01-01")]),
    }
    rows = ds.extract_facts("X", {"facts": {"us-gaap": gaap}})
    cost = pd.DataFrame([r for r in rows if r["metric"] == "cost_of_revenue"])
    assert sorted(cost["fiscal_year"]) == [2023, 2024, 2025]
    assert set(cost["tag"]) == {"CostOfGoodsAndServicesSold"}


def test_short_periods_and_non_10k_rows_are_dropped():
    q = _entry("2024-06-30", 5, "2024-04-01")                      # a quarter
    gaap = {"NetIncomeLoss": _tag([q, _entry("2024-12-31", 9, "2024-01-01"), {**_entry("2024-12-31", 7, "2024-01-01"), "form": "10-Q"}])}
    rows = ds.extract_facts("X", {"facts": {"us-gaap": gaap}})
    assert [(r["fiscal_year"], r["value"]) for r in rows] == [(2024, 9)]


def test_restatement_uses_latest_filing():
    gaap = {"Assets": _tag([_entry("2024-12-31", 100, filed="2025-02-01"), _entry("2024-12-31", 110, filed="2026-02-01")])}
    rows = ds.extract_facts("X", {"facts": {"us-gaap": gaap}})
    assert rows[0]["value"] == 110


def test_liabilities_derived_when_untagged():
    gaap = {"Assets": _tag([_entry("2024-12-31", 100)]),
            "StockholdersEquity": _tag([_entry("2024-12-31", 40)])}
    rows = ds.extract_facts("X", {"facts": {"us-gaap": gaap}})
    liab = [r for r in rows if r["metric"] == "liabilities"]
    assert len(liab) == 1 and liab[0]["value"] == 60 and liab[0]["tag"].startswith("derived:")
    assert not any(r["metric"] == "equity" for r in rows)


def test_tagged_liabilities_are_not_overwritten():
    gaap = {"Assets": _tag([_entry("2024-12-31", 100)]), "Liabilities": _tag([_entry("2024-12-31", 55)]),
            "StockholdersEquity": _tag([_entry("2024-12-31", 40)])}
    rows = ds.extract_facts("X", {"facts": {"us-gaap": gaap}})
    assert [r["value"] for r in rows if r["metric"] == "liabilities"] == [55]


def test_title_fallback_when_items_are_only_in_an_index():
    body = " ".join(["word"] * 400)
    text = (f"intro\\nRISK FACTORS \\n{body}\\nCYBERSECURITY\\nx\\n".replace("\\n", "\n")
            + "Item 1A\nRisk Factors\nPage\n28\nItem 7\nMD&A\nPage\n7\n")
    cf.TITLE_BOUNDS["ZZZ"] = {"Item 1A": (r"\nRISK FACTORS[ \t]*\n", r"\nCYBERSECURITY[ \t]*\n")}
    try:
        got = cf.sections_for("ZZZ", text)
    finally:
        del cf.TITLE_BOUNDS["ZZZ"]
    assert list(got) == ["Item 1A"] and len(got["Item 1A"].split()) >= 400


def test_thin_sections_are_dropped_without_a_fallback():
    assert cf.sections_for("NOFALLBACK", "Item 1A\nRisk Factors\nPage\n28\nItem 1B\nx\n") == {}
