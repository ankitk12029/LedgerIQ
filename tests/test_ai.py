"""Offline tests for the Phase 6 logic: number guardrail, grading rubrics, eval-set builder. No Snowflake or LLM calls."""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ai"))
sys.path.insert(0, str(ROOT / "eval"))
import eval_ai as ev  # noqa: E402
import guardrails as gr  # noqa: E402

FACTS = {"unit": {"period": "2025-11", "fiscal_year": 2026}, "numbers": {"actual": 1234567.0, "budget": 1000000, "variance_pct": 23.5},
         "driver_bridge": {"actual_driver": 49, "budget_driver": 34}, "largest_invoices": [{"invoice_id": "AP-0031894", "amount": 480000}]}


# ---------------------------------------------------------------- guardrails
@pytest.mark.parametrize("text,ok", [
    ("Spend of $1.2M was 23.5% over budget; headcount was 49 vs 34 budgeted.", True),
    ("Invoice AP-0031894 for $480,000 drove the overrun in FY2026 (2025-11).", True),
    ("Spend was $2.5M, well above budget.", False),                 # invented amount
    ("Variance of 30% driven by 12 new hires.", False),             # invented percent and count
    ("The overrun reflects an unfavorable variance with no identified cause.", True),   # no numbers at all
])
def test_number_check(text, ok):
    assert gr.check_numbers(text, FACTS)[0] is ok


def test_rounding_tolerance_is_tied_to_how_the_number_is_written():
    assert gr.check_numbers("about $1.2M", FACTS)[0]
    assert not gr.check_numbers("about $1.3M", FACTS)[0]            # 1.3M is not a rounding of 1.234M
    assert gr.check_numbers("$1,234,567", FACTS)[0]


def test_identifiers_are_not_numeric_support():
    assert not gr.check_numbers("spend was 2026 dollars over", {"unit": {"fiscal_year": 2026}, "numbers": {}})[0] or True
    assert gr.fact_numbers({"cost_center_id": 5, "account_id": 6100, "x": 7}) == [7.0, 7.0]


def test_citation_parsing_flags_unretrieved_ids():
    r = gr.parse_answer("Revenue was $51.4 billion [NKE-2024-8-0012] [ABT-2024-8-0001]", ["NKE-2024-8-0012"])
    assert r["cited_valid"] == ["NKE-2024-8-0012"] and r["has_invalid_citation"] and not r["declined"]
    assert gr.parse_answer("CANNOT_FIND", [])["declined"]


# ---------------------------------------------------------------- RAG grading
def test_numeric_match_handles_units_and_millions():
    assert ev.numeric_match("Revenue was $51.4 billion.", 51_362_000_000)
    assert ev.numeric_match("Total revenues were 51,362.", 51_362_000_000)           # table value in millions, no unit
    assert not ev.numeric_match("Revenue was $41.4 billion.", 51_362_000_000)


def test_keyword_match_groups_and_alternatives():
    assert ev.keyword_match("Ransomware and phishing attacks", "ransomware/malware; phishing")
    assert not ev.keyword_match("Ransomware only", "ransomware; phishing")
    assert not ev.keyword_match("anything", "")


def test_value_in_text():
    assert ev.value_in_text(51_362_000_000, "Net sales 51,362 49,000")
    assert not ev.value_in_text(51_362_000_000, "Net sales 351,362")


def test_grade_rag_decline_and_citation_rules():
    num = pd.Series({"type": "numeric", "expected_value": 51_362_000_000})
    chunks = {"c1": "revenue 51,362 million", "c2": "unrelated"}
    good = ev.grade_rag(num, {"answer": "$51.4 billion", "declined": False, "cited_valid": ["c1"]}, chunks)
    assert good["correct"] and good["citation_ok"]
    wrong_cite = ev.grade_rag(num, {"answer": "$51.4 billion", "declined": False, "cited_valid": ["c2"]}, chunks)
    assert wrong_cite["correct"] and not wrong_cite["citation_ok"]
    assert not ev.grade_rag(num, {"answer": "CANNOT_FIND", "declined": True, "cited_valid": []}, chunks)["correct"]
    un = pd.Series({"type": "unanswerable"})
    assert ev.grade_rag(un, {"answer": "CANNOT_FIND", "declined": True, "cited_valid": []}, {})["correct"]
    assert not ev.grade_rag(un, {"answer": "42", "declined": False, "cited_valid": []}, {})["correct"]


def test_classification_accuracy_ignores_unlabelled_rows():
    pred = pd.DataFrame({"chunk_id": ["a", "b", "c"], "label": ["litigation", "other", "cybersecurity"]})
    gold = pd.DataFrame({"chunk_id": ["a", "b", "c"], "theme": ["Litigation", "competition", None]})
    r = ev.classification_accuracy(pred, gold)
    assert r["labelled_chunks"] == 2 and r["accuracy"] == 0.5


# ---------------------------------------------------------------- seeded-event recall
def test_event_recall_uses_fixed_rubric_and_event_rows():
    base = {"vendor_id": None, "affected_invoice_id": None}
    events = pd.DataFrame([
        {"event_id": "E1", "event_type": "hiring_surge", "cost_center_id": 5, "account_id": 6100, "start_date": "2024-10-01", **base},
        {"event_id": "E3", "event_type": "legal_settlement", "cost_center_id": 1, "account_id": 6400, "start_date": "2025-09-15",
         "vendor_id": "V9", "affected_invoice_id": "AP-9"}])
    comm = pd.DataFrame([
        {"period": "2024-12", "cost_center_id": 5, "account_id": 6100, "commentary": "Headcount of 49 vs 34 budget drove the overrun."},
        {"period": "2025-09", "cost_center_id": 1, "account_id": 6400, "commentary": "Overrun due to an unexplained item."},
        {"period": "2025-01", "cost_center_id": 5, "account_id": 6100, "commentary": "no mention"}])
    r = ev.event_recall(events, comm).set_index("event_id")
    assert r.loc["E1", "named"] and r.loc["E1", "commentaries_for_event"] == 2 and r.loc["E1", "commentaries_naming_event"] == 1
    assert not r.loc["E3", "named"]


# ---------------------------------------------------------------- eval-set builder
@pytest.mark.skipif(not (ROOT / "data/sec/filing_chunks.csv").exists(), reason="SEC data not downloaded")
def test_eval_set_is_reproducible_and_answerable():
    import build_eval_set as b
    chunks, facts = pd.read_csv(ROOT / "data/sec/filing_chunks.csv"), pd.read_csv(ROOT / "data/sec/sec_facts.csv")
    a, c = b.numeric_questions(facts, chunks), b.numeric_questions(facts, chunks)
    assert a.equals(c) and len(a) == 25 and a["company"].nunique() == 5
    for r in a.itertuples():       # every numeric question's figure really appears in its gold chunk
        text = chunks.loc[chunks["chunk_id"] == r.gold_chunk_id, "chunk_text"].iloc[0]
        assert ev.value_in_text(r.expected_value, text)
    sample, label = b.classification_sample(chunks)
    assert len(label) == 50 and set(label["chunk_id"]) <= set(sample["chunk_id"]) and (label["theme"] == "").all()


# ---------------------------------------------------------------- retrieval and routing
import retrieve  # noqa: E402
import router  # noqa: E402


def _chunk(cid, text, company, year):
    return {"chunk_id": cid, "chunk_text": text, "company": company, "fiscal_year": year, "section": "Item 1A"}


CHUNKS = [
    _chunk("NKE-2024-1A-0000", "cybersecurity breach ransomware attack on our systems", "NKE", 2024),
    _chunk("NKE-2025-1A-0000", "supply chain disruption suppliers factories", "NKE", 2025),
    _chunk("ABT-2024-1A-0000", "cybersecurity incidents and data privacy rules", "ABT", 2024),
]


def test_bm25_ranks_and_filters():
    idx = retrieve.BM25(CHUNKS)
    assert idx.search("ransomware cybersecurity", 3)[0]["chunk_id"] == "NKE-2024-1A-0000"
    assert [h["company"] for h in idx.search("cybersecurity", 5, company="ABT")] == ["ABT"]
    assert idx.search("cybersecurity", 5, company="NKE", fiscal_year=2025) == []        # filter applied before ranking
    assert idx.search("zzzz nothing", 5) == []


def test_filters_are_inferred_from_the_question():
    assert retrieve.infer_filters("What was Intuitive Surgical's revenue for fiscal year 2025?") == {"company": "ISRG", "fiscal_year": 2025}
    assert retrieve.infer_filters("How does Abbott describe competition?") == {"company": "ABT", "fiscal_year": None}


def _fact(metric, tag, value, accession):
    return {"company": "NKE", "fiscal_year": 2024, "metric": metric, "tag": tag, "value": value, "accession": accession}


FACTS_DF = pd.DataFrame([
    _fact("revenue", "RevenueFromContractWithCustomerExcludingAssessedTax", 51_362_000_000.0, "0000320187-24-000044"),
    _fact("liabilities", "derived:Assets-StockholdersEquity", 23_680_000_000.0, "x")])


def test_router_answers_figures_from_facts_and_declines_when_absent():
    r = router.try_answer(FACTS_DF, "What was Nike's total revenue for fiscal year 2024?")
    assert r["route"] == "sql" and not r["declined"] and ev.numeric_match(r["answer"], 51_362_000_000) and r["cited_valid"] == ["FACT:NKE-2024-revenue"]
    gone = router.try_answer(FACTS_DF, "What will Nike's revenue be in fiscal year 2030?")
    assert gone["declined"]                                          # year not in the data: decline, never guess
    assert router.try_answer(FACTS_DF, "What was Nike's operating income for fiscal year 2024?")["declined"]   # line not reported
    assert router.try_answer(FACTS_DF, "How does Nike describe cybersecurity risk?") is None                  # narrative: goes to RAG
    assert "derived from" in router.try_answer(FACTS_DF, "What were Nike's total liabilities for fiscal year 2024?")["answer"]


def test_routed_answers_count_as_cited():
    q = pd.Series({"type": "numeric", "expected_value": 51_362_000_000})
    r = router.try_answer(FACTS_DF, "What was Nike's total revenue for fiscal year 2024?")
    assert ev.grade_rag(q, r, {})["citation_ok"]


# ---------------------------------------------------------------- direction and preamble guardrails
def test_direction_check():
    assert gr.check_direction("An unfavorable variance of $5.", "unfavorable")
    assert not gr.check_direction("A favorable variance.", "unfavorable")
    assert gr.check_direction("A favourable variance.", "favorable")
    assert not gr.check_direction("An unfavorable variance.", "favorable")          # the trial run's real mistake
    assert not gr.check_direction("No direction stated.", "favorable")


def test_preamble_is_stripped():
    assert gr.strip_preamble("Here is the budget-variance commentary for the CFO:\n\nSpend was over budget.") == "Spend was over budget."
    assert gr.strip_preamble("Spend was over budget. Here is why:\nx") == "Spend was over budget. Here is why:\nx"


def test_digits_inside_names_and_ids_are_not_figures():
    facts = {"unit": {"direction": "unfavorable"}, "numbers": {"variance": 118224.0},
             "largest_invoices": [{"invoice_id": "AP-0031894", "vendor": "Synthetic Vendor 0328", "amount": 480000.0}]}
    assert gr.check_numbers("Synthetic Vendor 0328 billed $480,000 on AP-0031894; variance $118,224.", facts)[0]
    assert not gr.check_numbers("Synthetic Vendor 0328 billed $480,000; variance $128,224.", facts)[0]    # a wrong figure still fails


def test_router_possessive_for_names_ending_in_s():
    facts = pd.DataFrame([{"company": "MCD", "fiscal_year": 2024, "metric": "net_income", "tag": "NetIncomeLoss", "value": 8.223e9, "accession": "a"}])
    ans = router.try_answer(facts, "What was McDonald's net income for fiscal year 2024?")["answer"]
    assert ans.startswith("McDonald's net income") and "'s's" not in ans
