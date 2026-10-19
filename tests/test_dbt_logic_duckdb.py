"""Run the dbt staging, intermediate and mart SQL plus the custom tests in DuckDB (no Snowflake needed).

The models use a portable SQL subset, so this checks the logic end to end on the real generated data:
reconciliations tie out, hard-failure tests return zero rows, and the warn-level rule tests catch the
seeded defects (compared with the ground-truth labels, which only this test reads).
"""
import re
import subprocess
import sys
from pathlib import Path

import duckdb
import jinja2
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
DBT = ROOT / "dbt"
VARS = yaml.safe_load((DBT / "dbt_project.yml").read_text())["vars"]
SEC = ROOT / "data" / "sec"


def _render(sql: str) -> str:
    env = jinja2.Environment()
    env.globals.update(
        ref=lambda n: n, source=lambda s, t: f"{s}_{t}", var=lambda n: VARS[n], config=lambda **kw: "")
    out = env.from_string(sql).render()
    return re.sub(r"\bnumber\(", "decimal(", out).replace("timestamp_ntz", "timestamp")


def _deps(sql: str) -> set:
    return set(re.findall(r"ref\('([^']+)'\)", sql))


class Ctx:
    """DuckDB connection plus the ground-truth labels and a flag for whether SEC data is present."""

    def __init__(self, con, labels, has_sec):
        self.execute, self.labels, self.has_sec = con.execute, labels, has_sec


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    gen = tmp_path_factory.mktemp("gen")
    subprocess.run([sys.executable, str(ROOT / "data_gen" / "generate_ledger.py"), "--out", str(gen)],
                   check=True, capture_output=True)
    c = duckdb.connect()
    sources = {f.stem: f for f in gen.glob("*.csv")}
    has_sec = (SEC / "sec_facts.csv").exists() and (SEC / "filing_chunks.csv").exists()
    if has_sec:
        sources.update({"sec_facts": SEC / "sec_facts.csv", "filing_chunks": SEC / "filing_chunks.csv"})
    for name, path in sources.items():
        c.execute(f"create table raw_{name} as select * from read_csv_auto('{path}', all_varchar=true)")
    models = {p.stem: p.read_text() for d in ("staging", "intermediate", "marts") for p in (DBT / "models" / d).glob("*.sql")}
    if not has_sec:
        models = {k: v for k, v in models.items() if k not in ("stg_sec_facts", "stg_filing_chunks", "mart_sec_kpis")}
    done = set()
    while len(done) < len(models):
        ready = [m for m, s in models.items() if m not in done and _deps(s) <= done]
        assert ready, "dependency cycle or missing model"
        for m in ready:
            c.execute(f"create table {m} as {_render(models[m])}")
            done.add(m)
    labels = c.execute(f"select * from read_csv_auto('{gen / 'anomaly_labels.csv'}', all_varchar=true)").fetchdf()
    return Ctx(c, labels, has_sec)


def _test_rows(con, name):
    return con.execute(_render((DBT / "tests" / f"{name}.sql").read_text())).fetchdf()


def _labels(con, defect):
    return set(con.labels.loc[con.labels["defect_type"] == defect, "record_id"])


HARD = ["assert_gl_documents_balance", "assert_pnl_total_equals_gl_total", "assert_budget_vs_actual_ties_to_sources",
        "assert_variance_bridge_foots", "assert_every_gl_account_in_hierarchy", "assert_depreciation_within_cost"]


@pytest.mark.parametrize("name", HARD)
def test_hard_failure_tests_return_no_rows(con, name):
    assert len(_test_rows(con, name)) == 0


def test_staging_row_counts_match_sources(con):
    for stg, raw in (("stg_gl_entry", "raw_fct_gl_entry"), ("stg_ap_invoice", "raw_fct_ap_invoice"),
                     ("stg_budget", "raw_fct_budget")):
        assert con.execute(f"select count(*) from {stg}").fetchone() == con.execute(f"select count(*) from {raw}").fetchone()


def test_ap_gl_mismatch_test_finds_exactly_the_seeded_defects(con):
    got = set(_test_rows(con, "assert_ap_amount_matches_gl")["invoice_id"])
    assert got == _labels(con, "ap_gl_mismatch") & set(con.execute("select invoice_id from stg_ap_invoice").fetchdf()["invoice_id"])


def test_late_posting_test_finds_exactly_the_seeded_defects(con):
    got = set(_test_rows(con, "assert_no_posting_after_close")["entry_id"].astype(int).astype(str))
    assert got == _labels(con, "out_of_period_posting")


def test_missing_cost_center_test_finds_exactly_the_seeded_defects(con):
    got = set(_test_rows(con, "assert_expense_lines_have_cost_center")["entry_id"].astype(int).astype(str))
    assert got == _labels(con, "missing_cost_center")


def test_duplicate_test_catches_seeded_duplicates(con):
    got = set(_test_rows(con, "assert_no_duplicate_vendor_amount_window")["invoice_id"])
    want = _labels(con, "duplicate_ap_invoice")
    assert len(got & want) / len(want) >= 0.99      # recall
    assert len(got & want) / len(got) >= 0.95       # precision (natural collisions are rare)


def test_budget_vs_actual_story(con):
    # the seeded hiring surge makes R&D - NA payroll the biggest unfavourable payroll variance in FY2025
    row = con.execute("""
        select c.cost_center_name, sum(v.variance_amount) as var
        from fct_budget_vs_actual v join dim_cost_center c using (cost_center_id)
        where v.account_id = 6100 and v.fiscal_year = 2025 group by 1 order by 2 desc limit 1""").fetchone()
    assert row[0] == "R&D - NA" and row[1] > 0


def test_unassigned_expense_shows_as_unbudgeted_variance(con):
    row = con.execute("""select sum(actual_amount), sum(budget_amount) from fct_budget_vs_actual
                         where department = 'Unassigned' and pnl_group <> 'Revenue'""").fetchone()
    assert row[0] > 0 and row[1] == 0


def test_materiality_flag_is_selective(con):
    n, m = con.execute("select count(*), sum(case when is_material then 1 else 0 end) from fct_budget_vs_actual").fetchone()
    assert 0 < m < 0.5 * n


def test_pnl_kpis_are_sane(con):
    gm, om = con.execute("select min(gross_margin_pct_actual), min(operating_margin_pct_actual) from fct_pnl_kpis").fetchone()
    assert gm is not None and -1 <= gm <= 1 and om is not None


def test_aging_buckets_cover_all_open_items(con):
    open_ap = con.execute("select count(*) from stg_ap_invoice where status = 'open'").fetchone()[0]
    assert con.execute("select count(*) from fct_ap_aging").fetchone()[0] == open_ap
    assert con.execute("select count(*) from fct_ar_aging").fetchone()[0] == con.execute(
        "select count(*) from stg_ar_invoice where status in ('open','partial')").fetchone()[0]


def test_working_capital_kpis(con):
    dso, dpo = con.execute("select dso_days, dpo_days from fct_working_capital_kpis").fetchone()
    assert 0 < dso < 365 and 0 < dpo < 365


def test_close_health_counts_seeded_exceptions(con):
    late = con.execute("select sum(late_posting_lines) from fct_close_health").fetchone()[0]
    assert late == len(_labels(con, "out_of_period_posting"))


def test_owner_forecast_accuracy_covers_all_submissions(con):
    assert con.execute("select count(*) from fct_owner_forecast_accuracy").fetchone() == con.execute(
        "select count(*) from stg_forecast_submission").fetchone()


def test_sec_kpis(con):
    if not con.has_sec:
        pytest.skip("data/sec not downloaded")
    rows = dict(con.execute("select company || fiscal_year, gross_margin_pct from mart_sec_kpis").fetchall())
    assert rows["MCD2024"] is None                  # MCD does not report cost of revenue
    assert 0 < rows["ISRG2024"] < 1


def test_commentary_packets_carry_the_evidence_but_not_the_answer(con):
    import sys
    sys.path.insert(0, str(ROOT / "ai"))
    import commentary as cm
    bva = con.execute("select * from fct_budget_vs_actual").fetchdf().astype({"actual_amount": float, "budget_amount": float, "variance_amount": float})
    bridge = con.execute("select * from fct_variance_bridge").fetchdf()
    ap = con.execute("""select g.period, g.account_id, g.cost_center_id, a.vendor_id, v.vendor_name, g.source_doc_id as invoice_id, g.debit as amount
                        from stg_gl_entry g join stg_ap_invoice a on g.source_doc_id = a.invoice_id join stg_vendor v on a.vendor_id = v.vendor_id
                        where g.source_system = 'AP_SUBLEDGER' and g.debit > 0""").fetchdf().astype({"amount": float})
    for df, cols in ((bridge, ["actual_driver", "budget_driver", "volume_effect", "rate_effect"]),):
        df[cols] = df[cols].astype(float)
    periods = sorted(bva["period"].unique())[-24:]
    units = cm.select_units(bva, periods)
    assert units["unit_id"].is_unique and set(units["grain"]) == {"cc_account", "account"}
    assert units.groupby(["grain", "period"]).size().max() <= max(cm.PER_PERIOD.values())
    # a settlement-month legal unit, if selected, must show the single large invoice in its facts (evidence, not the label)
    u = units[(units["period"] == "2025-09") & (units["account_id"] == 6400)]
    for _, r in u.iterrows():
        f = cm.build_packet(r, bva, bridge, ap)
        assert "settlement" not in cm.packet_json(f).lower()
        if r["grain"] == "cc_account" and r["cost_center_id"] == 1:
            assert any(i["amount"] == 480000 for i in f["largest_invoices"])
    for _, r in units.head(20).iterrows():
        f = cm.build_packet(r, bva, bridge, ap)
        assert f["numbers"]["variance"] == round(float(r["variance_amount"]), 2)
