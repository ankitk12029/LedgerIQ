"""Chunk downloaded 10-K HTML by section (Item 1A / 7 / 8) into ~800-token chunks, 100-token overlap.

Token counts are APPROXIMATED as words / 0.75 (600 words ~ 800 tokens, 75 words ~ 100 tokens);
no tokenizer dependency. Usage: python ingest/chunk_filings.py [--in data/sec] [--out data/sec]
"""
from __future__ import annotations

import argparse
import re
import warnings
from pathlib import Path

import pandas as pd
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

WANTED = {"1a": "Item 1A", "7": "Item 7", "8": "Item 8"}
MARKER = re.compile(r"(?im)^\s*item\s+(1a|1b|1c|2|7a|7|8|9a|9)\b")
CHUNK_WORDS, OVERLAP_WORDS = 600, 75
MIN_SECTION_WORDS = 300  # a shorter "section" is a table-of-contents stub, not the real text

# Some 10-Ks (MCD) only list "Item 1A ... Page 28" in a cross-reference index at the end and put
# the real text under their own uppercase headings. (start regex, end regex) per section.
TITLE_BOUNDS = {
    "MCD": {
        "Item 1A": (r"\nRISK FACTORS[ \t]*\n", r"\nCYBERSECURITY[ \t]*\n"),
        "Item 7": (r"MANAGEM\s*ENT.S VIEW OF THE BU\s*SINESS", r"\nSTOCK PERFORMANCE GRAPH[ \t]*\n"),
        "Item 8": (r"(?i)report of independent registered public accounting firm", r"\nDISCLOSURE CONTROLS[ \t]*\n"),
    },
}


def html_to_text(path: Path) -> str:
    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)  # inline-XBRL .htm parses fine as HTML
    soup = BeautifulSoup(path.read_bytes(), "lxml")
    for t in soup(["script", "style"]):
        t.decompose()
    text = soup.get_text("\n")
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"\n\s*\n+", "\n", text))


def split_sections(text: str) -> dict:
    """The table of contents also matches 'Item X', so keep the longest span per item."""
    marks = [(m.start(), m.group(1).lower()) for m in MARKER.finditer(text)]
    best = {}
    for i, (pos, item) in enumerate(marks):
        if item not in WANTED:
            continue
        end = next((p for p, it in marks[i + 1:] if it != item), len(text))
        if item not in best or end - pos > len(best[item]):
            best[item] = text[pos:end]
    return {WANTED[k]: v for k, v in best.items()}


def split_by_titles(text: str, bounds: dict) -> dict:
    out = {}
    for section, (start_re, end_re) in bounds.items():
        a = re.search(start_re, text)
        b = re.search(end_re, text[a.end():]) if a else None
        if a and b:
            out[section] = text[a.start():a.end() + b.start()]
    return out


def sections_for(ticker: str, text: str) -> dict:
    found = split_sections(text)
    thin = [k for k in WANTED.values() if len(found.get(k, "").split()) < MIN_SECTION_WORDS]
    if thin and ticker in TITLE_BOUNDS:
        found.update(split_by_titles(text, {k: v for k, v in TITLE_BOUNDS[ticker].items() if k in thin}))
    return {k: v for k, v in found.items() if len(v.split()) >= MIN_SECTION_WORDS}


def chunk_words(text: str):
    words = text.split()
    step = CHUNK_WORDS - OVERLAP_WORDS
    for i in range(0, max(len(words), 1), step):
        piece = words[i:i + CHUNK_WORDS]
        if len(piece) >= 50 or i == 0:
            yield " ".join(piece)
        if i + CHUNK_WORDS >= len(words):
            break


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", default="data/sec")
    ap.add_argument("--out", default="data/sec")
    a = ap.parse_args()
    rows = []
    for f in sorted((Path(a.inp) / "filings").glob("*.html")):
        ticker, fy = f.stem.split("_")
        for section, body in sections_for(ticker, html_to_text(f)).items():
            for n, chunk in enumerate(chunk_words(body)):
                rows.append({"chunk_id": f"{ticker}-{fy}-{section.split()[1]}-{n:04d}", "company": ticker,
                             "fiscal_year": int(fy), "section": section, "chunk_text": chunk})
    df = pd.DataFrame(rows)
    df.to_csv(Path(a.out) / "filing_chunks.csv", index=False)
    print(df.groupby(["company", "fiscal_year", "section"]).size().to_string())


if __name__ == "__main__":
    main()
