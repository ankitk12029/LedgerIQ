"""Build the fixed evaluation inputs for Phase 6 (seeded, reproducible):

  eval/rag_questions.csv                  25 numeric questions (answers from XBRL facts, only if the figure appears in a chunk),
                                          15 text-question drafts for YOU to verify, 5 unanswerable questions
  eval/classification_sample.csv          300 Item 1A chunks (60 per company) that Cortex will classify
  eval/classification_labels_TEMPLATE.csv 50 of those (10 per company) for YOU to label with one theme, blind to the model

Usage: python eval/build_eval_set.py          (needs data/sec/*.csv from ingest/)
Rows you must complete are marked verified=no (text questions) or have an empty theme (classification).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ai"))
import eval_ai  # noqa: E402

NAMES = {"ISRG": "Intuitive Surgical", "NKE": "Nike", "MCD": "McDonald's", "MDT": "Medtronic", "ABT": "Abbott"}
METRIC_TEXT = {"revenue": "total revenue", "net_income": "net income", "operating_income": "operating income", "assets": "total assets"}
THEMES = ["regulatory", "supply chain", "competition", "litigation", "cybersecurity", "other"]
TEXT_TOPICS = [
    ("cybersecurity", "What cybersecurity or data-security risks does {name} describe in its risk factors?", "Item 1A"),
    ("supply chain", "What supply chain or supplier risks does {name} describe?", "Item 1A"),
    ("competition", "How does {name} describe competition and the competitive risks it faces?", "Item 1A"),
]
UNANSWERABLE = [
    ("ISRG", "What was Intuitive Surgical's employee satisfaction score in fiscal 2025?"),
    ("NKE", "What will Nike's revenue be in fiscal year 2030?"),
    ("MCD", "How many customers visited McDonald's restaurants on Christmas Day 2024?"),
    ("MDT", "What is the name of Medtronic's largest private shareholder's dog?"),
    ("ABT", "What was Abbott's marketing budget for its 2031 product launches?"),
]


def numeric_questions(facts: pd.DataFrame, chunks: pd.DataFrame, n_per_company: int = 5, seed: int = 7) -> pd.DataFrame:
    f = facts[facts["metric"].isin(METRIC_TEXT) & ~facts["tag"].astype(str).str.startswith("derived")].copy()
    rows = []
    for _, r in f.iterrows():
        text = " ".join(chunks.loc[(chunks["company"] == r["company"]) & (chunks["fiscal_year"] == r["fiscal_year"]), "chunk_text"])
        gold = [c for c, t in zip(chunks["chunk_id"], chunks["chunk_text"])
                if c.startswith(f"{r['company']}-{int(r['fiscal_year'])}-") and eval_ai.value_in_text(r["value"], t)]
        if gold:   # only ask what the filing text can actually answer
            rows.append({"type": "numeric", "company": r["company"], "fiscal_year": int(r["fiscal_year"]),
                         "question": f"What was {NAMES[r['company']]}'s {METRIC_TEXT[r['metric']]} for fiscal year {int(r['fiscal_year'])}?",
                         "expected_value": float(r["value"]), "gold_chunk_id": gold[0], "verified": "auto", "_len": len(text)})
    q = pd.DataFrame(rows)
    return (q.groupby("company", group_keys=False).apply(lambda d: d.sample(min(n_per_company, len(d)), random_state=seed))
              .drop(columns="_len").reset_index(drop=True))


def text_questions(chunks: pd.DataFrame) -> pd.DataFrame:
    from sklearn.feature_extraction.text import TfidfVectorizer
    rows = []
    for ticker, name in NAMES.items():
        latest = chunks[(chunks["company"] == ticker) & (chunks["fiscal_year"] == chunks.loc[chunks["company"] == ticker, "fiscal_year"].max())]
        for theme, tmpl, section in TEXT_TOPICS:
            pool = latest[latest["section"] == section]
            q = tmpl.format(name=name)
            vec = TfidfVectorizer(stop_words="english").fit(pool["chunk_text"].tolist() + [q])
            sims = (vec.transform(pool["chunk_text"]) @ vec.transform([q]).T).toarray().ravel()
            best = pool.iloc[int(sims.argmax())]
            rows.append({"type": "text", "company": ticker, "fiscal_year": int(best["fiscal_year"]), "question": q, "expected_value": "",
                         "expected_keywords": "", "gold_chunk_id": best["chunk_id"], "suggested_snippet": best["chunk_text"][:400],
                         "verified": "no"})
    return pd.DataFrame(rows)


def classification_sample(chunks: pd.DataFrame, per_company: int = 60, label_per_company: int = 10, seed: int = 11):
    risk = chunks[chunks["section"] == "Item 1A"]
    sample = (risk.groupby("company", group_keys=False).apply(lambda d: d.sample(min(per_company, len(d)), random_state=seed))
                  .reset_index(drop=True))
    label = sample.groupby("company", group_keys=False).head(label_per_company).copy()
    label = label.sample(frac=1, random_state=seed)[["chunk_id", "company", "chunk_text"]].assign(theme="")
    return sample[["chunk_id", "company", "fiscal_year", "section"]], label


def main():
    chunks = pd.read_csv(ROOT / "data/sec/filing_chunks.csv")
    facts = pd.read_csv(ROOT / "data/sec/sec_facts.csv")
    num, txt = numeric_questions(facts, chunks), text_questions(chunks)
    un = pd.DataFrame([{"type": "unanswerable", "company": c, "question": q, "verified": "auto"} for c, q in UNANSWERABLE])
    qs = pd.concat([num, txt, un], ignore_index=True)
    qs.insert(0, "qid", [f"Q{i:02d}" for i in range(1, len(qs) + 1)])
    qs = qs.reindex(columns=["qid", "type", "company", "fiscal_year", "question", "expected_value", "expected_keywords",
                             "gold_chunk_id", "suggested_snippet", "verified"])
    out = ROOT / "eval"
    qs.to_csv(out / "rag_questions.csv", index=False)
    sample, label = classification_sample(chunks)
    sample.to_csv(out / "classification_sample.csv", index=False)
    label.to_csv(out / "classification_labels_TEMPLATE.csv", index=False)
    print(qs["type"].value_counts().to_dict(), "| sample", len(sample), "| to label", len(label), "| themes:", THEMES)


if __name__ == "__main__":
    main()
