"""Chunk retrieval for the filings assistant. Two interchangeable backends behind one function:

  bm25    lexical BM25 over the 10-K chunks, in process. Works on trial accounts (no embedding model needed).
  cortex  Snowflake Cortex Search service (embeddings + keywords). Needs a paid account: AI function EMBED_TEXT_768 is
          blocked on trials, which is why bm25 is the default here.

Set LIQ_RETRIEVER=cortex to switch. Filters (company, fiscal year, section) are applied before ranking in both.
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter

import cortex

TOKEN = re.compile(r"[a-z0-9][a-z0-9'&\-.]*[a-z0-9]|[a-z0-9]")
STOP = set("a an and are as at be by for from has have in is it its of on or that the this to was were will with which our we their not may".split())
COMPANY_WORDS = {"ISRG": ["intuitive surgical", "intuitive"], "NKE": ["nike"], "MCD": ["mcdonald"], "MDT": ["medtronic"], "ABT": ["abbott"]}
YEAR = re.compile(r"(?:fiscal(?:\s+year)?|fy)\s*'?(20\d\d)", re.I)


def tokens(text: str) -> list:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP]


class BM25:
    def __init__(self, chunks: list, k1: float = 1.5, b: float = 0.75):
        """chunks: dicts with chunk_id, chunk_text, company, fiscal_year, section."""
        self.chunks, self.k1, self.b = chunks, k1, b
        self.tf = [Counter(tokens(c["chunk_text"])) for c in chunks]
        self.len = [sum(t.values()) for t in self.tf]
        self.avg = sum(self.len) / len(self.len)
        df = Counter(w for t in self.tf for w in t)
        n = len(chunks)
        self.idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in df.items()}

    def search(self, query: str, k: int = 5, company=None, fiscal_year=None, section=None) -> list:
        q = tokens(query)
        scored = []
        for i, c in enumerate(self.chunks):
            if (company and c["company"] != company) or (fiscal_year and str(c["fiscal_year"]) != str(fiscal_year)) or (section and c["section"] != section):
                continue
            tf, dl, s = self.tf[i], self.len[i], 0.0
            for w in q:
                f = tf.get(w, 0)
                if f:
                    s += self.idf.get(w, 0) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avg))
            if s > 0:
                scored.append((s, i))
        return [dict(self.chunks[i], score=s) for s, i in sorted(scored, reverse=True)[:k]]


def infer_filters(question: str) -> dict:
    """Company and fiscal year named in the question (the same cue a person would use to filter)."""
    low = question.lower()
    company = next((t for t, words in COMPANY_WORDS.items() if any(w in low for w in words)), None)
    m = YEAR.search(question)
    return {"company": company, "fiscal_year": int(m.group(1)) if m else None}


_INDEX: dict = {}


def _index(cur) -> BM25:
    if "bm25" not in _INDEX:
        cur.execute("SELECT chunk_id, chunk_text, company, fiscal_year, section FROM AI.FILING_CHUNKS_SRC")
        _INDEX["bm25"] = BM25([dict(zip(["chunk_id", "chunk_text", "company", "fiscal_year", "section"], r)) for r in cur.fetchall()])
    return _INDEX["bm25"]


def search(cur, question: str, k: int = 5, company=None, fiscal_year=None, section=None, backend: str | None = None) -> list:
    backend = backend or os.environ.get("LIQ_RETRIEVER", "bm25")
    if backend == "cortex":
        return cortex.search(cur, question, k, company, fiscal_year, section)
    return _index(cur).search(question, k, company, fiscal_year, section)
