"""Seed known BUSINESS EVENTS into the SYNTHETIC ledger.

Unlike defects, events are legitimate activity (a hiring surge, a vendor price increase, a one-off
settlement). They give variance commentary a ground truth to be graded against, and they are NOT
errors: anomaly detectors may flag them, and that is a true "unusual but valid" item.
Ground truth is written to business_events, which models and commentary prompts never read.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

PAYROLL_ACCOUNTS = [6100, 6110]


def specs(cfg: dict, event_type: str) -> list:
    return [e for e in cfg.get("events", []) if e["type"] == event_type]


def ramp_factor(ts: pd.DatetimeIndex, start: pd.Timestamp, ramp_months: int) -> np.ndarray:
    """0 before `start`, then rises linearly to 1 over `ramp_months` months."""
    k = (ts.year - start.year) * 12 + ts.month - start.month
    return np.where(k < 0, 0.0, np.minimum(1.0, (k + 1) / ramp_months))


def _cc_id(ccs: pd.DataFrame, name: str) -> int:
    hit = ccs.loc[ccs["name"] == name, "cost_center_id"]
    if hit.empty:
        raise ValueError(f"event cost center {name!r} not in dim_cost_center")
    return int(hit.iloc[0])


def apply_hiring_surge(je_ts: pd.Series, je_acct: np.ndarray, je_cc: np.ndarray, je_amt: np.ndarray,
                       ccs: pd.DataFrame, cfg: dict):
    """Ramp payroll/benefit JE amounts up for one cost center. Returns (amounts, records)."""
    je_amt, records = je_amt.copy(), []
    for s in specs(cfg, "hiring_surge"):
        cc, start = _cc_id(ccs, s["cost_center"]), pd.Timestamp(s["start"])
        mult = 1 + (s["payroll_multiplier"] - 1) * ramp_factor(pd.DatetimeIndex(je_ts), start, s["ramp_months"])
        mask = (je_cc == cc) & np.isin(je_acct, PAYROLL_ACCOUNTS)
        new = np.round(je_amt[mask] * mult[mask], 2)
        impact = float((new - je_amt[mask]).sum())
        je_amt[mask] = new
        records.append({
            "event_id": s["id"], "event_type": "hiring_surge",
            "description": f"{s['cost_center']} headcount and payroll ramp up to x{s['payroll_multiplier']} "
                           f"over {s['ramp_months']} months from {s['start']}",
            "start_date": s["start"], "end_date": None, "cost_center_id": cc, "account_id": 6100,
            "vendor_id": None, "affected_invoice_id": None,
            "magnitude": s["payroll_multiplier"], "approx_impact_usd": round(impact, 2)})
    return je_amt, records


def apply_vendor_price_increase(ap: pd.DataFrame, vend: pd.DataFrame, cfg: dict):
    """Raise prices for the largest vendor in a category from a start date. Run BEFORE defect
    injection so duplicate invoices copy the new amount. Returns (ap, records)."""
    ap, records = ap.copy(), []
    for s in specs(cfg, "vendor_price_increase"):
        in_cat = set(vend.loc[vend["category"] == s["vendor_category"], "vendor_id"])
        spend = ap[ap["vendor_id"].isin(in_cat)].groupby("vendor_id")["amount"].sum()
        vid = spend.idxmax()
        mask = (ap["vendor_id"] == vid) & (ap["invoice_date"] >= pd.Timestamp(s["start"]))
        new = np.round(ap.loc[mask, "amount"] * s["multiplier"], 2)
        impact = float((new - ap.loc[mask, "amount"]).sum())
        ap.loc[mask, "amount"] = new
        records.append({
            "event_id": s["id"], "event_type": "vendor_price_increase",
            "description": f"Largest {s['vendor_category']} vendor {vid} raises prices x{s['multiplier']} from {s['start']}",
            "start_date": s["start"], "end_date": None, "cost_center_id": None,
            "account_id": int(ap.loc[mask, "_account"].mode().iloc[0]), "vendor_id": vid,
            "affected_invoice_id": None, "magnitude": s["multiplier"], "approx_impact_usd": round(impact, 2)})
    return ap, records


def apply_legal_settlement(ap: pd.DataFrame, ccs: pd.DataFrame, cfg: dict):
    """Turn one clean AP invoice into a one-off settlement. Run AFTER defect injection; only rows
    that are not defects and have no duplicate twin are eligible. Returns (ap, records)."""
    ap, records = ap.copy(), []
    for s in specs(cfg, "legal_settlement"):
        cc, when = _cc_id(ccs, s["cost_center"]), pd.Timestamp(s["date"])
        has_twin = ap.duplicated(["vendor_id", "amount"], keep=False)
        ok = ap["_defect"].isna() & ~has_twin & (ap["_account"] == s["account_id"])
        cand = ap[ok]
        idx = (cand["invoice_date"] - when).abs().idxmin()
        old = float(ap.at[idx, "amount"])
        ap.at[idx, "amount"] = float(s["amount"])
        ap.at[idx, "_cc"] = cc
        if "_event" not in ap.columns:
            ap["_event"] = None
        ap.at[idx, "_event"] = s["id"]
        records.append({
            "event_id": s["id"], "event_type": "legal_settlement",
            "description": f"One-off legal settlement of ${s['amount']:,.0f} charged to {s['cost_center']}",
            "start_date": str(ap.at[idx, "invoice_date"].date()), "end_date": str(ap.at[idx, "invoice_date"].date()),
            "cost_center_id": cc, "account_id": s["account_id"], "vendor_id": ap.at[idx, "vendor_id"],
            "affected_invoice_id": None, "magnitude": float(s["amount"]),
            "approx_impact_usd": round(float(s["amount"]) - old, 2)})
    return ap, records
