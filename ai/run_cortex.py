"""Run Phase 6 on Snowflake.   python ai/run_cortex.py <step> [--model M] [--limit N]

  setup       create AI tables and the retrieval source table (add --cortex-search on a paid account)
  classify    CLASSIFY_TEXT on the 246 sampled risk chunks, SUMMARIZE on 15 MD&A chunks; scores accuracy if you labelled 50
  rag-eval    ask every verified question in eval/rag_questions.csv (figures routed to SEC facts, text via BM25 RAG), grade, log
  commentary-recheck  re-apply the current guardrails to stored commentary (no LLM calls)
  commentary  draft variance commentary for the largest material variances, run the number check, score seeded-event recall

Same SNOWFLAKE_* environment variables as the other scripts. Results: eval/results/*.csv, AI.* tables, EVAL.EVAL_RUNS.
Every number is computed from model output against fixed rubrics and labels; nothing is estimated.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
for sub in ("ai", "ingest", "ml"):
    sys.path.insert(0, str(ROOT / sub))
import commentary as cm  # noqa: E402
import cortex  # noqa: E402
import eval_ai  # noqa: E402
import guardrails as gr  # noqa: E402
import load_to_snowflake as ls  # noqa: E402
import prompts  # noqa: E402
import rag  # noqa: E402
import run_snowflake_ml as ml  # noqa: E402  (reuses query / save / log_metrics helpers)

RESULTS = ROOT / "eval" / "results"


def read_labels(path: Path) -> pd.DataFrame:
    """Hand-edited CSVs: Excel for Mac saves Mac Roman, not UTF-8. Try UTF-8 first, then fall back."""
    for enc in ("utf-8-sig", "mac_roman"):
        try:
            return pd.read_csv(path, encoding=enc)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"cannot decode {path}")


def setup(con, args):
    ml.run_sql_file(con, "05_cortex_ai.sql")
    print("created AI tables and AI.FILING_CHUNKS_SRC (retrieval source)")
    if args.cortex_search:                      # paid accounts only: trials block the embedding function
        ml.run_sql_file(con, "06_cortex_search.sql")
        print("created AI.FILINGS_SEARCH; wait for indexing, then export LIQ_RETRIEVER=cortex")


def classify(con, args):
    cur = con.cursor()
    sample = pd.read_csv(ROOT / "eval/classification_sample.csv")
    ids = ", ".join(f"'{i}'" for i in sample["chunk_id"])
    text = ml.query(con, f"SELECT chunk_id, chunk_text FROM STAGING.STG_FILING_CHUNKS WHERE chunk_id IN ({ids})")
    cur.execute("DELETE FROM AI.FILING_INSIGHTS WHERE task = 'classify'")
    preds = []
    for i, r in enumerate(text.itertuples(), 1):
        label = cortex.classify_text(cur, r.chunk_text, prompts.CLASSIFY_CATEGORIES)
        preds.append({"chunk_id": r.chunk_id, "label": label})
        cur.execute("INSERT INTO AI.FILING_INSIGHTS (chunk_id, task, result, model) VALUES (%s, 'classify', %s, 'CLASSIFY_TEXT')", (r.chunk_id, label))
        if i % 50 == 0:
            print("classified", i)
    pred = pd.DataFrame(preds)
    pred.to_csv(RESULTS / "classification_predictions.csv", index=False)
    print(pred["label"].value_counts().to_dict())
    mdna = ml.query(con, "SELECT chunk_id, chunk_text FROM STAGING.STG_FILING_CHUNKS WHERE section = 'Item 7' ORDER BY HASH(chunk_id) LIMIT 15")
    cur.execute("DELETE FROM AI.FILING_INSIGHTS WHERE task = 'summarize'")
    for r in mdna.itertuples():
        cur.execute("INSERT INTO AI.FILING_INSIGHTS (chunk_id, task, result, model) VALUES (%s, 'summarize', %s, 'SUMMARIZE')",
                    (r.chunk_id, cortex.summarize(cur, r.chunk_text)))
    gold_path = ROOT / "eval/classification_labels.csv"
    if gold_path.exists():
        res = eval_ai.classification_accuracy(pred, read_labels(gold_path))
        print(json.dumps(res, indent=2))
        ml.log_metrics(con, str(uuid.uuid4()), {"classification_accuracy": res["accuracy"], "classification_labelled_chunks": res["labelled_chunks"]})
    else:
        print("no eval/classification_labels.csv yet: label eval/classification_labels_TEMPLATE.csv (50 chunks) to get accuracy")


def rag_eval(con, args):
    cur = con.cursor()
    qs = read_labels(ROOT / "eval/rag_questions.csv")
    qs = qs[qs["verified"].isin(["auto", "yes"])]
    if args.limit:
        qs = qs.head(args.limit)
    modes = {"routed": [True], "rag_only": [False], "both": [True, False]}[args.mode]
    for route in modes:
        name = "routed" if route else "rag_only"
        rows = []
        for q in qs.itertuples(index=False):
            s = pd.Series(q._asdict())
            res = rag.ask(cur, s["question"], model=args.model, route=route)
            g = eval_ai.grade_rag(s, res, res["chunk_text"])
            rows.append({"qid": s["qid"], "type": s["type"], "route": res["route"], "question": s["question"], "answer": res["answer"],
                         "declined": res["declined"], "cited": ",".join(res["cited_valid"]), "invalid_citation": res["has_invalid_citation"],
                         "latency_ms": res["latency_ms"], **g})
            print(name, s["qid"], "ok" if g["correct"] else "MISS", "|", res["answer"][:90].replace("\n", " "))
        out = pd.DataFrame(rows)
        out.to_csv(RESULTS / f"rag_eval_{name}.csv", index=False)
        summ = eval_ai.rag_summary(out)
        summ["invalid_citation_rate"] = float(out["invalid_citation"].mean())
        summ["median_latency_ms"] = float(out["latency_ms"].median())
        by_type = out[out["answerable"]].groupby("type")["correct"].mean().round(3).to_dict()
        print(name, json.dumps({**summ, "accuracy_by_type": by_type}, indent=2, default=float))
        ml.log_metrics(con, str(uuid.uuid4()), {f"rag_{name}_{k}": v for k, v in summ.items() if v is not None})


def commentary(con, args):
    cur = con.cursor()
    bva = ml.query(con, "SELECT * FROM MARTS.FCT_BUDGET_VS_ACTUAL")
    bridge = ml.query(con, "SELECT * FROM MARTS.FCT_VARIANCE_BRIDGE")
    ap_lines = ml.query(con, "SELECT g.period, g.account_id, g.cost_center_id, a.vendor_id, v.vendor_name, g.source_doc_id AS invoice_id, g.debit AS amount "
                             "FROM STAGING.STG_GL_ENTRY g JOIN STAGING.STG_AP_INVOICE a ON g.source_doc_id = a.invoice_id "
                             "JOIN STAGING.STG_VENDOR v ON a.vendor_id = v.vendor_id WHERE g.source_system = 'AP_SUBLEDGER' AND g.debit > 0")
    numeric = ((bva, ["actual_amount", "budget_amount", "variance_amount", "variance_pct"]),
               (bridge, ["actual_driver", "budget_driver", "volume_effect", "rate_effect"]),
               (ap_lines, ["amount"]))
    for df, cols in numeric:
        df[cols] = df[cols].astype(float)
    bva["is_favorable"] = bva["is_favorable"].astype(bool)
    periods = sorted(bva["period"].unique())[-24:]
    units = cm.select_units(bva, periods)
    if args.limit:
        units = units.head(args.limit)
    print(len(units), "units to comment on")
    cur.execute("DELETE FROM AI.VARIANCE_COMMENTARY")
    rows = []
    for u in units.itertuples(index=False):
        u = pd.Series(u._asdict())
        facts = cm.build_packet(u, bva, bridge, ap_lines)
        out = cortex.complete(cur, prompts.COMMENTARY_PROMPT.format(facts=cm.packet_json(facts)), args.model, max_tokens=250)
        text = gr.strip_preamble(out["text"])
        nums_ok, bad = gr.check_numbers(text, facts)
        dir_ok = gr.check_direction(text, facts["unit"]["direction"])
        ok = nums_ok and dir_ok
        cc = None if pd.isna(u["cost_center_id"]) else int(u["cost_center_id"])
        rows.append({"unit_id": u["unit_id"], "grain": u["grain"], "period": u["period"], "account_id": int(u["account_id"]), "cost_center_id": cc,
                     "commentary": text, "number_check_passed": nums_ok, "direction_check_passed": dir_ok,
                     "guardrails_passed": ok, "unsupported_numbers": ";".join(bad)})
        cur.execute("INSERT INTO AI.VARIANCE_COMMENTARY (unit_id, grain, period, account_id, cost_center_id, facts, commentary, number_check_passed, "
                    "unsupported_numbers, direction_check_passed, model, prompt_version, status) "
                    "SELECT %s, %s, %s, %s, %s, PARSE_JSON(%s), %s, %s, PARSE_JSON(%s), %s, %s, %s, %s",
                    (u["unit_id"], u["grain"], u["period"], int(u["account_id"]), cc, json.dumps(facts, default=float), text, nums_ok, json.dumps(bad), dir_ok,
                     args.model, prompts.COMMENTARY_VERSION, "draft" if ok else "rejected"))
    report_commentary(con, pd.DataFrame(rows), args.model)


def report_commentary(con, comm: pd.DataFrame, model: str) -> None:
    """Score a set of commentaries. Event recall is shown for ALL drafts and for drafts that PASSED the guardrails:
    only the second is what a reviewer would ever see as a usable draft."""
    comm.to_csv(RESULTS / "variance_commentary.csv", index=False)
    events = ml.query(con, "SELECT * FROM EVAL.BUSINESS_EVENTS")
    for c in ("cost_center_id", "account_id"):
        events[c] = pd.to_numeric(events[c])
    rec_all = eval_ai.event_recall(events, comm)
    rec_ok = eval_ai.event_recall(events, comm[comm["guardrails_passed"]])
    rec = rec_all.merge(rec_ok, on=["event_id", "event_type"], suffixes=("_all_drafts", "_passed_drafts"))
    rec.to_csv(RESULTS / "commentary_event_recall.csv", index=False)
    summ = {"model": model, "commentaries": len(comm), "number_check_pass_rate": float(comm["number_check_passed"].mean()),
            "direction_check_pass_rate": float(comm["direction_check_passed"].mean()), "guardrails_pass_rate": float(comm["guardrails_passed"].mean()),
            "events_named_all_drafts": int(rec["named_all_drafts"].sum()), "events_named_passed_drafts": int(rec["named_passed_drafts"].sum()),
            "events_total": len(rec)}
    print(rec.to_string(index=False))
    print(json.dumps(summ, indent=2))
    ml.log_metrics(con, str(uuid.uuid4()), {f"commentary_{k}": v for k, v in summ.items() if k != "model"})


def commentary_recheck(con, args):
    """Re-apply the (current) guardrails to commentary already stored in AI.VARIANCE_COMMENTARY. No LLM calls."""
    df = ml.query(con, "SELECT unit_id, grain, period, account_id, cost_center_id, facts, commentary, model FROM AI.VARIANCE_COMMENTARY")
    rows, cur = [], con.cursor()
    for r in df.itertuples():
        facts = json.loads(r.facts)
        text = gr.strip_preamble(r.commentary)
        nums_ok, bad = gr.check_numbers(text, facts)
        dir_ok = gr.check_direction(text, facts["unit"]["direction"])
        ok = nums_ok and dir_ok
        cur.execute("UPDATE AI.VARIANCE_COMMENTARY SET commentary = %s, number_check_passed = %s, direction_check_passed = %s, "
                    "unsupported_numbers = PARSE_JSON(%s), status = %s WHERE unit_id = %s",
                    (text, nums_ok, dir_ok, json.dumps(bad), "draft" if ok else "rejected", r.unit_id))
        rows.append({"unit_id": r.unit_id, "grain": r.grain, "period": r.period, "account_id": int(r.account_id),
                     "cost_center_id": None if pd.isna(r.cost_center_id) else int(r.cost_center_id), "commentary": text,
                     "number_check_passed": nums_ok, "direction_check_passed": dir_ok, "guardrails_passed": ok, "unsupported_numbers": ";".join(bad)})
    report_commentary(con, pd.DataFrame(rows), df["model"].iloc[0])


STEPS = {"setup": setup, "classify": classify, "rag-eval": rag_eval, "commentary": commentary, "commentary-recheck": commentary_recheck}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=list(STEPS))
    ap.add_argument("--model", default=cortex.DEFAULT_MODEL)
    ap.add_argument("--cortex-search", action="store_true", help="setup: also create the Cortex Search service (not available on trials)")
    ap.add_argument("--mode", choices=["routed", "rag_only", "both"], default="both", help="rag-eval: structured routing for figures, pure RAG, or both")
    ap.add_argument("--limit", type=int, default=0, help="only the first N questions / units (cheap trial run)")
    args = ap.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    con = ls.connect()
    try:
        con.cursor().execute("USE DATABASE LEDGERIQ")
        STEPS[args.step](con, args)
    finally:
        con.close()


if __name__ == "__main__":
    main()
