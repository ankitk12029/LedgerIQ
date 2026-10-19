"""Retrieve-then-answer over the 10-K chunks with citations, a refusal rule and a full audit log."""
from __future__ import annotations

import json
import time
import uuid

import cortex
import guardrails as gr
import prompts
import retrieve
import router


def ask(cur, question: str, company: str | None = None, fiscal_year: int | None = None, k: int = 5,
        model: str = cortex.DEFAULT_MODEL, log: bool = True, route: bool = True) -> dict:
    t0 = time.time()
    if route and (res := router.try_answer(_facts(cur), question)) is not None:
        res.update({"log_id": str(uuid.uuid4()), "question": question, "latency_ms": int((time.time() - t0) * 1000)})
        if log:
            _log(cur, res, {"company": None, "fiscal_year": None}, "sql-router", router.ROUTER_VERSION, None, None)
        return res
    inferred = retrieve.infer_filters(question)
    company, fiscal_year = company or inferred["company"], fiscal_year or inferred["fiscal_year"]
    hits = retrieve.search(cur, question, k, company, fiscal_year)
    context = "\n\n".join(f"[{h['chunk_id']}] {h['chunk_text']}" for h in hits)
    out = cortex.complete(cur, prompts.RAG_PROMPT.format(context=context, question=question), model)
    ids = [h["chunk_id"] for h in hits]
    parsed = gr.parse_answer(out["text"], ids)
    res = {"log_id": str(uuid.uuid4()), "question": question, "answer": out["text"], "retrieved": ids,
           "chunk_text": {h["chunk_id"]: h["chunk_text"] for h in hits}, "latency_ms": int((time.time() - t0) * 1000), **parsed}
    res["route"] = "rag"
    if log:
        _log(cur, res, {"company": company, "fiscal_year": fiscal_year}, model, prompts.RAG_VERSION, out["input_tokens"], out["output_tokens"])
    return res


_FACTS: dict = {}


def _facts(cur):
    if "df" not in _FACTS:
        import pandas as pd
        cur.execute("SELECT company, fiscal_year, metric, tag, value, accession FROM STAGING.STG_SEC_FACTS")
        df = pd.DataFrame(cur.fetchall(), columns=["company", "fiscal_year", "metric", "tag", "value", "accession"])
        df["value"], df["fiscal_year"] = df["value"].astype(float), df["fiscal_year"].astype(int)
        _FACTS["df"] = df
    return _FACTS["df"]


def _log(cur, res, filters, model, version, in_tok, out_tok):
    cur.execute(
        "INSERT INTO AI.RAG_LOG (log_id, question, filters, retrieved_chunk_ids, answer, cited_chunk_ids, declined, latency_ms, model, "
        "prompt_version, input_tokens, output_tokens) SELECT %s, %s, PARSE_JSON(%s), PARSE_JSON(%s), %s, PARSE_JSON(%s), %s, %s, %s, %s, %s, %s",
        (res["log_id"], res["question"], json.dumps(filters), json.dumps(res["retrieved"]), res["answer"], json.dumps(res["cited_valid"]),
         res["declined"], res["latency_ms"], model, version, in_tok, out_tok))
