"""Retrieve-then-answer over the 10-K chunks with citations, a refusal rule and a full audit log."""
from __future__ import annotations

import json
import time
import uuid

import cortex
import guardrails as gr
import prompts


def ask(cur, question: str, company: str | None = None, fiscal_year: int | None = None, k: int = 5,
        model: str = cortex.DEFAULT_MODEL, log: bool = True) -> dict:
    t0 = time.time()
    hits = cortex.search(cur, question, k, company, fiscal_year)
    context = "\n\n".join(f"[{h['chunk_id']}] {h['chunk_text']}" for h in hits)
    out = cortex.complete(cur, prompts.RAG_PROMPT.format(context=context, question=question), model)
    ids = [h["chunk_id"] for h in hits]
    parsed = gr.parse_answer(out["text"], ids)
    res = {"log_id": str(uuid.uuid4()), "question": question, "answer": out["text"], "retrieved": ids,
           "chunk_text": {h["chunk_id"]: h["chunk_text"] for h in hits}, "latency_ms": int((time.time() - t0) * 1000), **parsed}
    if log:
        cur.execute(
            "INSERT INTO AI.RAG_LOG (log_id, question, filters, retrieved_chunk_ids, answer, cited_chunk_ids, declined, latency_ms, model, "
            "prompt_version, input_tokens, output_tokens) SELECT %s, %s, PARSE_JSON(%s), PARSE_JSON(%s), %s, PARSE_JSON(%s), %s, %s, %s, %s, %s, %s",
            (res["log_id"], question, json.dumps({"company": company, "fiscal_year": fiscal_year}), json.dumps(ids), out["text"],
             json.dumps(parsed["cited_valid"]), parsed["declined"], res["latency_ms"], model, prompts.RAG_VERSION,
             out["input_tokens"], out["output_tokens"]))
    return res
