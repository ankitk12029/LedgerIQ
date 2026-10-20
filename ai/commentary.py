"""Variance commentary: SQL-computed fact packets in, short drafts out. The LLM only narrates; it never calculates.

Units commented on (chosen by size of variance, never by looking at the seeded events):
  cc_account : cost center x account x month, the largest material variances per month
  account    : company-wide account x month, the largest material variances per month
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

PER_PERIOD = {"cc_account": 3, "account": 2}


def _r(x, nd=2):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), nd)


def select_units(bva: pd.DataFrame, periods: list) -> pd.DataFrame:
    """bva = MARTS.FCT_BUDGET_VS_ACTUAL. Returns one row per unit to comment on."""
    b = bva[bva["period"].isin(periods)]
    cc = b[b["cost_center_id"].notna()].assign(grain="cc_account")
    acct = (b.groupby(["period", "fiscal_year", "fiscal_quarter", "account_id", "account_name", "pnl_group", "pnl_line", "favorable_direction"],
                      as_index=False)[["actual_amount", "budget_amount", "variance_amount"]].sum()
              .assign(grain="account", cost_center_id=np.nan, cost_center_name="All cost centers", department="All", function_group="All"))
    acct["variance_pct"] = np.where(acct["budget_amount"] == 0, np.nan, acct["variance_amount"] / acct["budget_amount"])
    acct["is_material"] = acct["variance_amount"].abs() >= np.maximum(acct["budget_amount"].abs() * 0.05, 25000)
    acct["is_favorable"] = np.where(acct["favorable_direction"] == "higher", acct["variance_amount"] >= 0, acct["variance_amount"] <= 0)
    units = []
    for grain, df in (("cc_account", cc), ("account", acct)):
        df = df[df["is_material"]].assign(abs_var=lambda d: d["variance_amount"].abs())
        units.append(df.sort_values(["period", "abs_var"], ascending=[True, False]).groupby("period").head(PER_PERIOD[grain]).assign(grain=grain))
    u = pd.concat(units, ignore_index=True)
    u["unit_id"] = (u["grain"] + "|" + u["period"] + "|" + u["account_id"].astype(int).astype(str) + "|"
                    + u["cost_center_id"].fillna(0).astype(int).astype(str))
    return u


def build_packet(unit: pd.Series, bva: pd.DataFrame, bridge: pd.DataFrame, ap_lines: pd.DataFrame) -> dict:
    """Everything the model may mention. `ap_lines` = AP debit lines with period, account_id, cost_center_id, vendor_id, vendor_name, invoice_id, amount."""
    cc = None if pd.isna(unit["cost_center_id"]) else int(unit["cost_center_id"])
    acct = int(unit["account_id"])
    period = unit["period"]
    py = f"{int(period[:4]) - 1}{period[4:]}"
    scope = (bva["account_id"] == acct) & ((bva["cost_center_id"] == cc) if cc is not None else True)
    prior = bva[scope & (bva["period"] == py)]["actual_amount"].sum() if (bva["period"] == py).any() else None
    nums = {"actual": _r(unit["actual_amount"]), "budget": _r(unit["budget_amount"]), "variance": _r(unit["variance_amount"]),
            "variance_pct": _r(unit["variance_pct"] * 100, 1) if pd.notna(unit["variance_pct"]) else None,
            "prior_year_same_month_actual": _r(prior)}
    facts = {"unit": {"period": period, "fiscal_year": int(unit["fiscal_year"]), "account": unit["account_name"], "pnl_line": unit["pnl_line"],
                      "cost_center": None if cc is None else unit["cost_center_name"], "scope": "company-wide" if cc is None else "cost center",
                      "direction": "favorable" if unit["is_favorable"] else "unfavorable",
                      "position_vs_budget": "above budget" if unit["variance_amount"] > 0 else "below budget" if unit["variance_amount"] < 0 else "on budget"},
             "numbers": nums}
    br = bridge[(bridge["period"] == period) & (bridge["account_id"] == acct)]
    br = br[br["cost_center_id"].isna()] if cc is None else br[br["cost_center_id"] == cc]
    if len(br):
        r = br.iloc[0]
        facts["driver_bridge"] = {"driver": r["driver_name"], "actual_driver": _r(r["actual_driver"], 0), "budget_driver": _r(r["budget_driver"], 0),
                                  "volume_effect": _r(r["volume_effect"]), "rate_effect": _r(r["rate_effect"])}
    lines = ap_lines[(ap_lines["account_id"] == acct) & ((ap_lines["cost_center_id"] == cc) if cc is not None else True)]
    cur = lines[lines["period"] == period]
    if len(cur):
        top = cur.nlargest(3, "amount")
        facts["largest_invoices"] = [{"invoice_id": r.invoice_id, "vendor": r.vendor_name, "amount": _r(r.amount)} for r in top.itertuples()]
        if (lines["period"] == py).any():
            now = cur.groupby("vendor_name")["amount"].sum()
            before = lines[lines["period"] == py].groupby("vendor_name")["amount"].sum()
            chg = now.sub(before, fill_value=0).sort_values(ascending=False).head(3)
            facts["vendor_spend_change_vs_prior_year"] = [{"vendor": v, "current": _r(now.get(v, 0)), "prior_year": _r(before.get(v, 0)),
                                                           "change": _r(c)} for v, c in chg.items()]
    return facts


def packet_json(facts: dict) -> str:
    return json.dumps(facts, indent=1, default=float)
