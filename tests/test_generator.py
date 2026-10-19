"""Generator tests: determinism, defect rates, ledger integrity, FP&A layer and seeded events.

Runs the real generator (about 3 seconds) into a temp directory, twice, with the fixed seed.
"""
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CFG = yaml.safe_load((ROOT / "data_gen" / "config.yaml").read_text())


def _run(out: Path) -> Path:
    subprocess.run([sys.executable, str(ROOT / "data_gen" / "generate_ledger.py"), "--out", str(out)],
                   check=True, capture_output=True)
    return out


@pytest.fixture(scope="module")
def run_a(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("a"))


@pytest.fixture(scope="module")
def run_b(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("b"))


def _csv(run, name, **kw):
    return pd.read_csv(run / f"{name}.csv", **kw)


def test_deterministic_with_fixed_seed(run_a, run_b):
    a = json.loads((run_a / "data_manifest.json").read_text())
    b = json.loads((run_b / "data_manifest.json").read_text())
    assert a["sha256"] == b["sha256"]


def test_manifest_is_marked_synthetic(run_a):
    assert json.loads((run_a / "data_manifest.json").read_text())["synthetic"] is True


def test_defect_counts_match_configured_rates(run_a):
    m = json.loads((run_a / "data_manifest.json").read_text())
    rows = {"ap_rows": m["row_counts"]["fct_ap_invoice"], "gl_rows": m["row_counts"]["fct_gl_entry"]}
    table = {"ap_rows": "fct_ap_invoice", "gl_rows": "fct_gl_entry"}
    for defect, spec in CFG["defect_rates"].items():
        expected = spec["rate"] * rows[spec["of"]]
        got = m["defect_counts"][defect][table[spec["of"]]]   # mismatch is labelled on both AP and GL; count the base table
        assert abs(got - expected) <= 0.02 * expected, (defect, got, expected)


def test_every_gl_document_balances(run_a):
    gl = _csv(run_a, "fct_gl_entry")
    d = gl.groupby("source_doc_id")[["debit", "credit"]].sum()
    assert ((d["debit"] - d["credit"]).abs() < 0.01).all()


def test_duplicate_defects_have_a_twin(run_a):
    ap, labels = _csv(run_a, "fct_ap_invoice"), _csv(run_a, "anomaly_labels")
    dup_ids = labels.loc[labels["defect_type"] == "duplicate_ap_invoice", "record_id"]
    twins = ap.groupby(["vendor_id", "amount"])["invoice_id"].transform("size")
    assert (twins[ap["invoice_id"].isin(dup_ids)] >= 2).all()


def test_fiscal_calendar(run_a):
    p = _csv(run_a, "dim_period").set_index("period")
    assert len(p) == CFG["months"]
    assert p.loc["2023-04", "fiscal_year"] == 2024 and p.loc["2023-04", "fiscal_month"] == 1
    assert p.loc["2024-03", "fiscal_year"] == 2024 and p.loc["2024-03", "fiscal_quarter"] == 4
    assert p.loc["2024-04", "fiscal_year"] == 2025
    assert p["is_closed"].all()


def test_budget_shape_and_sign(run_a):
    b, acct = _csv(run_a, "fct_budget"), _csv(run_a, "dim_account")
    assert (b["budget_amount"] > 0).all()
    typ = b.merge(acct, on="account_id")["account_type"]
    assert set(typ) == {"revenue", "expense"}
    assert b.loc[typ.eq("revenue").to_numpy(), "cost_center_id"].isna().all()
    assert b.loc[typ.eq("expense").to_numpy(), "cost_center_id"].notna().all()
    assert not b.duplicated(["period", "account_id", "cost_center_id"]).any()


def test_budget_does_not_know_about_events(run_a):
    # FY budgets are built from PRIOR-year actuals, so the surge year is under-budgeted
    ev = _csv(run_a, "business_events").set_index("event_id")
    cc = int(ev.loc["EVT-001", "cost_center_id"])
    dr = _csv(run_a, "fct_driver")
    hc = dr[(dr["cost_center_id"] == cc) & (dr["driver_name"] == "headcount")].set_index("period")
    assert hc.loc["2026-03", "actual_value"] > 1.4 * hc.loc["2026-03", "budget_value"]
    assert hc.loc["2024-04", "actual_value"] == hc.loc["2024-04", "budget_value"]


def test_owner_forecast_origins_and_horizons(run_a):
    f = _csv(run_a, "fct_forecast_submission")
    assert f["origin_period"].nunique() == 11
    assert set(f["horizon_months"]) == {1, 2, 3}
    assert set(f.loc[f["origin_period"] == "2026-01", "target_period"]) == {"2026-01", "2026-02", "2026-03"}
    assert (f["owner_forecast"] > 0).all()


def test_events_ground_truth(run_a):
    ev = _csv(run_a, "business_events")
    assert sorted(ev["event_id"]) == ["EVT-001", "EVT-002", "EVT-003"]
    assert (ev["approx_impact_usd"] > 0).all()
    inv = ev.loc[ev["event_id"] == "EVT-003", "affected_invoice_id"].iloc[0]
    labels, ap = _csv(run_a, "anomaly_labels"), _csv(run_a, "fct_ap_invoice")
    assert inv not in set(labels["record_id"])          # a legitimate settlement is not a seeded defect
    assert ap.loc[ap["invoice_id"] == inv, "amount"].iloc[0] == 480000
