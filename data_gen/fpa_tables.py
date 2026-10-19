"""Build the SYNTHETIC FP&A layer: calendar, hierarchies, budget, owner forecasts, drivers.

Budgets are built the way a finance team would: prior fiscal-year actuals x planned growth x
cost-center bias, spread by last year's monthly seasonality. They do not know about the seeded
business events, so those events show up as variances. Uses its own RNG stream so the ledger
itself is unaffected by anything done here.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import seed_events as ev

# cost_category -> (pnl_group, pnl_line, pnl_line_order)
PNL_MAP = {
    "revenue": ("Revenue", "Revenue", 10), "COGS": ("COGS", "Cost of Revenue", 20),
    "Payroll": ("Opex", "Compensation", 30), "IT": ("Opex", "Technology", 40),
    "Facilities": ("Opex", "Facilities", 50), "Professional": ("Opex", "Professional Services", 60),
    "Marketing": ("Opex", "Sales & Marketing", 70), "Travel": ("Opex", "Travel & Supplies", 80),
    "Supplies": ("Opex", "Travel & Supplies", 80), "Depreciation": ("Opex", "Depreciation", 90),
}
FUNCTION_GROUP = {
    "R&D": "R&D", "Sales": "Commercial", "Marketing": "Commercial", "Support": "Commercial",
    "Finance": "G&A", "IT": "G&A", "HR": "G&A", "Legal": "G&A",
    "Manufacturing": "Operations", "Operations": "Operations",
}


def fiscal_cols(period: pd.Series, start_month: int):
    """(fiscal_year, fiscal_month, fiscal_quarter); FY is named for the calendar year it ends in."""
    p = pd.PeriodIndex(period, freq="M")
    y, m = p.year.to_numpy(), p.month.to_numpy()
    fy = y + (m >= start_month) if start_month > 1 else y
    fm = (m - start_month) % 12 + 1
    return fy, fm, (fm - 1) // 3 + 1


def build_dim_period(start, end, cfg) -> pd.DataFrame:
    months = pd.period_range(start, end, freq="M")
    d = pd.DataFrame({"period": months.strftime("%Y-%m"), "period_start": months.start_time.normalize(),
                      "period_end": months.end_time.normalize()})
    d["fiscal_year"], d["fiscal_month"], d["fiscal_quarter"] = fiscal_cols(d["period"], cfg["fpa"]["fiscal_year_start_month"])
    d["close_date"] = d["period_end"] + pd.Timedelta(days=cfg["period_close_offset_days"])
    as_of = end + pd.Timedelta(days=cfg["period_close_offset_days"] + 1)  # books for the last month are closed
    d["is_closed"] = d["close_date"] <= as_of
    return d


def build_hierarchies(acct: pd.DataFrame, ccs: pd.DataFrame):
    rows = []
    for a in acct.itertuples():
        if a.account_type in ("asset", "liability"):
            rows.append((a.account_id, "BS", "Balance Sheet", "Assets" if a.account_type == "asset" else "Liabilities", 0, None))
        else:
            grp, line, order = PNL_MAP[a.cost_category]
            rows.append((a.account_id, "IS", grp, line, order, "higher" if grp == "Revenue" else "lower"))
    ah = pd.DataFrame(rows, columns=["account_id", "statement", "pnl_group", "pnl_line", "pnl_line_order", "favorable_direction"])
    dept = ccs["name"].str.split(" - ").str[0]
    ch = pd.DataFrame({"cost_center_id": ccs["cost_center_id"], "department": dept,
                       "function_group": dept.map(FUNCTION_GROUP), "region": ccs["region"]})
    return ah, ch


def _profit_loss_actuals(gl: pd.DataFrame, acct: pd.DataFrame, dim_period: pd.DataFrame) -> pd.DataFrame:
    pl = gl.merge(acct[["account_id", "account_type"]], on="account_id")
    pl = pl[pl["account_type"].isin(["revenue", "expense"])].copy()
    pl["amount"] = np.where(pl["account_type"] == "revenue", pl["credit"] - pl["debit"], pl["debit"] - pl["credit"])
    return pl.merge(dim_period[["period", "fiscal_year", "fiscal_month"]], on="period")


def build_budget(pl: pd.DataFrame, dim_period: pd.DataFrame, ccs: pd.DataFrame, cfg: dict, rng) -> pd.DataFrame:
    f = cfg["fpa"]
    dept = ccs.set_index("cost_center_id")["name"].str.split(" - ").str[0]
    bias = dept.map(f.get("budget_bias_by_function", {})).fillna(1.0)
    period_of = dim_period.set_index(["fiscal_year", "fiscal_month"])["period"]
    s = f["budget_noise_sigma"]
    parts = []
    for kind, keys, growth, opt in (("expense", ["account_id", "cost_center_id"], f["plan_growth_expense"], 1.0),
                                    ("revenue", ["account_id"], f["plan_growth_revenue"], f["revenue_optimism"])):
        sub = pl[pl["account_type"] == kind]
        keyed = sub[sub["cost_center_id"].notna()] if kind == "expense" else sub
        annual = keyed.groupby(["fiscal_year"] + keys)["amount"].sum()
        month_tot = sub.groupby(["fiscal_year", "fiscal_month"])["amount"].sum()
        years = sorted(annual.index.get_level_values("fiscal_year").unique())
        for fy in years:
            src = fy - 1 if fy - 1 in years else fy        # first year has no history: run-rate plan
            factor = 1 + growth if src != fy else 1.0
            ann = annual.xs(src, level="fiscal_year")
            ann = ann[ann > 0]
            share = month_tot.xs(src, level="fiscal_year")
            share = share / share.sum()
            base = ann.rename("annual").reset_index()
            base["annual"] *= factor * opt * rng.lognormal(-s ** 2 / 2, s, len(base))
            if kind == "expense":
                base["annual"] *= base["cost_center_id"].map(bias).to_numpy()
            else:
                base["cost_center_id"] = pd.array([pd.NA] * len(base), dtype="Int64")
            for fm, sh in share.items():
                part = base.copy()
                part["period"] = period_of.loc[(fy, fm)]
                part["budget_amount"] = np.round(part["annual"] * sh, 2)
                parts.append(part.drop(columns="annual"))
    b = pd.concat(parts, ignore_index=True).sort_values(["period", "account_id", "cost_center_id"], kind="stable")
    b["cost_center_id"] = b["cost_center_id"].astype("Int64")
    b["version"] = "ORIGINAL_BUDGET"
    fy_start = dim_period.groupby("fiscal_year")["period_start"].min()
    first_fy = dim_period.set_index("period").loc[b["period"], "fiscal_year"].to_numpy()
    b["approved_on"] = (pd.Series(first_fy).map(fy_start) - pd.Timedelta(days=30)).to_numpy()
    b.insert(0, "budget_id", np.arange(1, len(b) + 1))
    return b[["budget_id", "period", "account_id", "cost_center_id", "budget_amount", "version", "approved_on"]].reset_index(drop=True)


def build_owner_forecast(pl, budget, dim_period, cfg, rng) -> pd.DataFrame:
    """Quarterly owner submissions: horizons 1-3 months by cost center, anchored on budget and run-rate."""
    o = cfg["fpa"]["owner_forecast"]
    periods = dim_period["period"].tolist()
    exp = pl[(pl["account_type"] == "expense") & pl["cost_center_id"].notna()].copy()
    exp["cost_center_id"] = exp["cost_center_id"].astype(int)
    spend = exp.groupby(["period", "cost_center_id"])["amount"].sum().unstack("cost_center_id").reindex(periods).fillna(0.0)
    bexp = budget[budget["cost_center_id"].notna()].copy()
    bexp["cost_center_id"] = bexp["cost_center_id"].astype(int)
    bud = bexp.groupby(["period", "cost_center_id"])["budget_amount"].sum().unstack("cost_center_id").reindex(periods).fillna(0.0)
    cc_ids = spend.columns.to_numpy()
    cc_bias = rng.normal(o["bias_mean"], o["bias_sd"], len(cc_ids))
    gm = (1 + cfg["fpa"]["plan_growth_expense"]) ** (1 / 12) - 1
    fm = dim_period["fiscal_month"].to_numpy()
    rows = []
    for i in range(3, len(periods) - 2):
        if (fm[i] - 1) % 3 != 0:      # submissions at the start of each fiscal quarter
            continue
        trailing = spend.iloc[i - 3:i].mean().to_numpy()
        for h in (1, 2, 3):
            t = i + h - 1
            base = o["budget_weight"] * bud.iloc[t].to_numpy() + (1 - o["budget_weight"]) * trailing * (1 + gm) ** (h + 1)
            fc = base * (1 + cc_bias) * rng.lognormal(-o["noise_sigma"] ** 2 / 2, o["noise_sigma"], len(cc_ids))
            rows.append(pd.DataFrame({
                "origin_period": periods[i], "target_period": periods[t], "horizon_months": h,
                "cost_center_id": cc_ids, "owner_forecast": np.round(fc, 2),
                "submitted_on": dim_period["period_start"].iloc[i]}))
    return pd.concat(rows, ignore_index=True)


def build_drivers(pl, budget, dim_period, ccs, cc_w, days, w, je_params, cfg) -> pd.DataFrame:
    """headcount by cost center (HR-system stand-in) and units sold (company level).

    Headcount comes from the EXPECTED payroll for each cost center (no noise, no defects), so the
    payroll variance can be split into volume (heads) and rate (cost per head).
    """
    f = cfg["fpa"]
    periods = dim_period["period"].tolist()
    idx = np.arange(len(periods))
    month_share = pd.Series(w, index=days).groupby(days.strftime("%Y-%m")).sum().reindex(periods).to_numpy()
    docs = je_params["je_docs"] * je_params["payroll_share"]
    growth = 1.005 ** idx
    cc_ids = ccs["cost_center_id"].to_numpy()
    rows = []
    surge = {s["cost_center"]: s for s in ev.specs(cfg, "hiring_surge")}
    starts = pd.DatetimeIndex(dim_period["period_start"])
    for j, cc in enumerate(cc_ids):
        exp_pay = docs * month_share * cc_w[j] * je_params["payroll_mean"] * growth
        hc = exp_pay / f["standard_cost_per_head"]
        s = surge.get(ccs.loc[ccs["cost_center_id"] == cc, "name"].iloc[0])
        mult = np.ones(len(periods))
        if s:
            mult = 1 + (s["payroll_multiplier"] - 1) * ev.ramp_factor(starts, pd.Timestamp(s["start"]), s["ramp_months"])
        rows.append(pd.DataFrame({
            "period": periods, "cost_center_id": cc, "driver_name": "headcount",
            "actual_value": np.maximum(1, np.round(hc * mult)), "budget_value": np.maximum(1, np.round(hc))}))
    # units: product revenue / price. Plan price is frozen at the start of each fiscal year.
    price = f["base_unit_price"] * (1 + f["unit_price_growth"] * idx / 12)
    fy = dim_period["fiscal_year"].to_numpy()
    plan_price = pd.Series(price).groupby(fy).transform("first").to_numpy()
    rev = pl[pl["account_id"] == 4000].groupby("period")["amount"].sum().reindex(periods).fillna(0.0).to_numpy()
    brev = budget[budget["account_id"] == 4000].groupby("period")["budget_amount"].sum().reindex(periods).fillna(0.0).to_numpy()
    rows.append(pd.DataFrame({
        "period": periods, "cost_center_id": pd.array([pd.NA] * len(periods), dtype="Int64"), "driver_name": "units_sold",
        "actual_value": np.round(rev / price), "budget_value": np.round(brev / plan_price)}))
    d = pd.concat(rows, ignore_index=True)
    d["cost_center_id"] = d["cost_center_id"].astype("Int64")
    return d


def build_fpa(cfg, gl, acct, ccs, cc_w, days, w, je_params, start, end) -> dict:
    rng = np.random.default_rng(cfg["seed"] + 1000)
    dim_period = build_dim_period(start, end, cfg)
    ah, ch = build_hierarchies(acct, ccs)
    pl = _profit_loss_actuals(gl, acct, dim_period)
    budget = build_budget(pl, dim_period, ccs, cfg, rng)
    owner = build_owner_forecast(pl, budget, dim_period, cfg, rng)
    drivers = build_drivers(pl, budget, dim_period, ccs, cc_w, days, w, je_params, cfg)
    return {"dim_period": dim_period, "dim_account_hierarchy": ah, "dim_cost_center_hierarchy": ch,
            "fct_budget": budget, "fct_forecast_submission": owner, "fct_driver": drivers}
