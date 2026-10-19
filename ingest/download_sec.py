"""Download PUBLIC SEC EDGAR data: XBRL facts + last 3 10-K filings for 5 companies.

SEC requires a descriptive User-Agent with contact info. Set it yourself:
    export SEC_USER_AGENT="Your Name your.email@example.com"
Usage: python ingest/download_sec.py [--out data/sec] [--refresh]
Raw companyfacts JSON and filings are cached under --out so reruns are polite to SEC.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import pandas as pd
import requests

COMPANIES = {  # ticker -> CIK
    "ISRG": 1035267, "NKE": 320187, "MCD": 63908, "MDT": 1613103, "ABT": 1800,
}
# metric -> candidate us-gaap tags, first one present wins per company
METRICS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"],
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
    "operating_income": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss"],
    "assets": ["Assets"],
    "liabilities": ["Liabilities"],
}
EQUITY_TAGS = {  # helper for deriving liabilities; not written to the output
    "equity": ["StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "StockholdersEquity"],
}
N_YEARS = 3


def session() -> requests.Session:
    ua = os.environ.get("SEC_USER_AGENT")
    if not ua or "@" not in ua:
        raise SystemExit('Set SEC_USER_AGENT="Your Name your.email@example.com" (SEC requires contact info).')
    s = requests.Session()
    s.headers.update({"User-Agent": ua, "Accept-Encoding": "gzip, deflate"})
    return s


def get(s, url, **kw):
    time.sleep(0.2)  # stay well under SEC's 10 req/s limit
    r = s.get(url, timeout=60, **kw)
    r.raise_for_status()
    return r


def _annual_values(gaap: dict, tag: str, priority: int) -> list:
    """FY values of one us-gaap tag from 10-Ks (instant facts, or ~12-month duration facts)."""
    frames = []
    for unit, entries in gaap[tag]["units"].items():
        df = pd.DataFrame(entries)
        df = df[(df["form"] == "10-K") & (df["fp"] == "FY")]
        if "start" in df:  # duration facts: keep ~12-month periods only
            d = (pd.to_datetime(df["end"]) - pd.to_datetime(df["start"])).dt.days
            df = df[d.between(350, 380)]
        if not df.empty:
            frames.append(df.assign(tag=tag, unit=unit, priority=priority))
    return frames


def extract_facts(ticker: str, facts: dict) -> list:
    """Per fiscal year, take the first tag in METRICS priority order that has a value for that year.

    Choosing one tag per company is wrong: companies retire tags, so the first tag can hold only
    old years (ISRG and NKE CostOfRevenue stops in 2017 / 2011).
    """
    gaap = facts["facts"].get("us-gaap", {})
    rows = []
    for metric, tags in {**METRICS, **EQUITY_TAGS}.items():
        frames = [f for pri, tag in enumerate(tags) if tag in gaap for f in _annual_values(gaap, tag, pri)]
        if not frames:
            continue
        df = pd.concat(frames)
        # same period end: best tag priority, then most recently filed (picks up restatements)
        df = df.sort_values(["end", "priority", "filed"], ascending=[True, True, False]).drop_duplicates("end")
        for _, r in df.tail(N_YEARS).iterrows():
            rows.append({"company": ticker, "fiscal_year": int(pd.to_datetime(r["end"]).year), "metric": metric,
                         "tag": r["tag"], "value": r["val"], "unit": r["unit"], "period_end": r["end"], "accession": r["accn"]})
    out = pd.DataFrame(rows)
    if out.empty:
        return []
    # Several issuers (ABT, MCD, NKE) do not tag Liabilities: derive it as total assets minus total equity.
    have = set(out.loc[out["metric"] == "liabilities", "period_end"])
    eq = out[out["metric"] == "equity"].set_index("period_end")
    for _, a in out[out["metric"] == "assets"].iterrows():
        if a["period_end"] not in have and a["period_end"] in eq.index:
            e = eq.loc[a["period_end"]]
            rows.append({**a.to_dict(), "metric": "liabilities", "tag": f"derived:Assets-{e['tag']}",
                         "value": a["value"] - e["value"]})
    return [r for r in rows if r["metric"] != "equity"]


def latest_10k_urls(s, cik: int) -> list:
    sub = get(s, f"https://data.sec.gov/submissions/CIK{cik:010d}.json").json()["filings"]["recent"]
    out = []
    for form, acc, doc, rep in zip(sub["form"], sub["accessionNumber"], sub["primaryDocument"], sub["reportDate"]):
        if form == "10-K":
            out.append({"accession": acc, "report_date": rep, "fiscal_year": int(rep[:4]),
                        "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}"})
    return sorted(out, key=lambda x: x["report_date"])[-N_YEARS:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/sec")
    ap.add_argument("--refresh", action="store_true", help="re-download even if cached files exist")
    args = ap.parse_args()
    out = Path(args.out)
    (out / "filings").mkdir(parents=True, exist_ok=True)
    (out / "companyfacts").mkdir(exist_ok=True)
    s = None  # created on first use so the User-Agent check only fires when the network is needed

    def client():
        nonlocal s
        s = s or session()
        return s

    facts_rows = []
    for ticker, cik in COMPANIES.items():
        print(ticker, "facts")
        cache = out / "companyfacts" / f"{ticker}.json"
        if cache.exists() and not args.refresh:
            facts = json.loads(cache.read_text())
        else:
            facts = get(client(), f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json").json()
            cache.write_text(json.dumps(facts))
        facts_rows += extract_facts(ticker, facts)
        for f in latest_10k_urls(client(), cik):
            path = out / "filings" / f"{ticker}_{f['fiscal_year']}.html"
            print(ticker, f["fiscal_year"], f["url"], "(cached)" if path.exists() and not args.refresh else "")
            if not path.exists() or args.refresh:
                path.write_bytes(get(client(), f["url"]).content)
    pd.DataFrame(facts_rows).to_csv(out / "sec_facts.csv", index=False)
    print("wrote", len(facts_rows), "fact rows")


if __name__ == "__main__":
    main()
