"""Forecast accuracy: ML vs naive vs seasonal naive vs the owner (human) forecast, on rolling origins.

Unit of forecast: monthly spend for one cost center. Every method is scored on exactly the same
(origin, target month, cost center) rows, so differences are not an artefact of coverage.
  MAPE  = mean(|f - a| / a)               WAPE = sum|f - a| / sum(a)  (robust to small series)
  bias  = sum(f - a) / sum(a)  (positive = over-forecast spend)       coverage = share of actuals inside the ML interval
"""
from __future__ import annotations

import numpy as np
import pandas as pd

METHODS = ["ml", "naive", "seasonal_naive", "owner"]


def build_comparison(actuals: pd.DataFrame, ml: pd.DataFrame, owner: pd.DataFrame) -> pd.DataFrame:
    """actuals: period 'YYYY-MM', cost_center_id, spend.   ml: origin_period, cost_center_id, target_period, forecast, lower, upper.
    owner: origin_period, target_period, cost_center_id, owner_forecast. Returns one row per origin x target x cost center."""
    a = actuals.assign(cost_center_id=actuals["cost_center_id"].astype(int))
    spend = a.set_index(["period", "cost_center_id"])["spend"]
    df = ml.assign(cost_center_id=ml["cost_center_id"].astype(int)).merge(
        owner.assign(cost_center_id=owner["cost_center_id"].astype(int)),
        on=["origin_period", "target_period", "cost_center_id"], how="inner")
    o, t = pd.PeriodIndex(df["origin_period"], freq="M"), pd.PeriodIndex(df["target_period"], freq="M")
    df["horizon"] = [(tt - oo).n + 1 for oo, tt in zip(o, t)]
    key = lambda periods: list(zip(periods.astype(str), df["cost_center_id"]))  # noqa: E731
    df["actual"] = spend.reindex(key(t)).to_numpy()
    df["naive"] = spend.reindex(key(o - 1)).to_numpy()                 # last month known at the origin
    df["seasonal_naive"] = spend.reindex(key(t - 12)).to_numpy()       # same month a year earlier
    df = df.rename(columns={"forecast": "ml"}).rename(columns={"owner_forecast": "owner"})
    cols = ["origin_period", "target_period", "horizon", "cost_center_id", "actual", *METHODS, "lower", "upper"]
    return df[cols].dropna(subset=["actual", *METHODS]).reset_index(drop=True)


def metrics(df: pd.DataFrame, by: str | None = None) -> pd.DataFrame:
    groups = [("ALL", df)] if by is None else list(df.groupby(by))
    rows = []
    for g, d in groups:
        for m in METHODS:
            err = d[m] - d["actual"]
            row = {"scope": by or "all", "group_name": str(g), "method": m, "n": len(d),
                   "mape": float((err.abs() / d["actual"]).mean()),
                   "wape": float(err.abs().sum() / d["actual"].sum()),
                   "bias": float(err.sum() / d["actual"].sum())}
            if m == "ml":
                row["interval_coverage"] = float(((d["actual"] >= d["lower"]) & (d["actual"] <= d["upper"])).mean())
            rows.append(row)
    return pd.DataFrame(rows)


def improvement(m: pd.DataFrame, baseline: str = "naive") -> pd.DataFrame:
    """Relative MAPE improvement of every method over `baseline` within each scope/group (positive = better)."""
    base = m[m["method"] == baseline].set_index(["scope", "group_name"])["mape"]
    out = m.copy()
    out["mape_improvement_vs_" + baseline] = [1 - r.mape / base[(r.scope, r.group_name)] for r in out.itertuples()]
    return out


def full_report(comp: pd.DataFrame, holdout_origin: str) -> pd.DataFrame:
    parts = [metrics(comp), metrics(comp, "horizon"), metrics(comp[comp["origin_period"] == holdout_origin].assign(holdout=holdout_origin), "holdout")]
    return improvement(pd.concat(parts, ignore_index=True), "naive")


def rolling_origin_wins(comp: pd.DataFrame) -> pd.DataFrame:
    """Per origin: MAPE of each method, so you can see whether an ML win is consistent or one lucky quarter."""
    m = metrics(comp, "origin_period")
    return m.pivot(index="group_name", columns="method", values="mape")[METHODS]


if __name__ == "__main__":
    # offline smoke test: use real generated data with the naive forecast standing in for ML
    import sys
    data = sys.argv[1] if len(sys.argv) > 1 else "data/generated"
    gl = pd.read_csv(f"{data}/fct_gl_entry.csv")
    acct = pd.read_csv(f"{data}/dim_account.csv")
    g = gl.merge(acct, on="account_id")
    e = g[(g["account_type"] == "expense") & g["cost_center_id"].notna()]
    act = (e["debit"] - e["credit"]).groupby([e["period"], e["cost_center_id"]]).sum().rename("spend").reset_index()
    own = pd.read_csv(f"{data}/fct_forecast_submission.csv")
    fake = own.rename(columns={"owner_forecast": "forecast"}).assign(lower=lambda d: d.forecast * 0.8, upper=lambda d: d.forecast * 1.2)
    comp = build_comparison(act, fake[["origin_period", "cost_center_id", "target_period", "forecast", "lower", "upper"]], own)
    print(full_report(comp, "2026-01").query("scope in ['all', 'holdout']").round(3).to_string(index=False))
    print(np.round(rolling_origin_wins(comp), 3))
