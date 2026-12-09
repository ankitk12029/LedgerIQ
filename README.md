# LedgerIQ

Finance data quality, forecasting and anomaly detection on Snowflake and dbt, built on synthetic general-ledger data.

**All data is synthetic** (generated in `data_gen/`, seed 42). No real company's data is used.

## What it does

| Question finance asks | How LedgerIQ answers it |
| --- | --- |
| Can we trust this month's ledger? | dbt models and tests on ~250K synthetic GL lines with 6 seeded error types |
| Is anything unusual? | Deterministic rules plus a row-level IsolationForest model |
| Where will each cost center land? | Snowflake ML forecasts for 20 cost centers, backtested against a naive baseline |
| How do actuals compare with plan? | Plan-vs-actual models with budget, owner forecasts and drivers |

## Results (synthetic data, seed 42)

| Measure | Result |
| --- | --- |
| Anomaly detection, held-out window (rules + IsolationForest) | 94.0% recall at 92.6% precision |
| Forecast, 6 rolling origins | 16.3% MAPE vs 19.2% for a naive forecast (about 15% better) and 14.8% for the owner forecasts |

The owner forecasts still beat the model on this data. They're reported anyway, because a model has to beat a real baseline before anyone relies on it.

## Design principles

- SQL computes the numbers; models are checked against a baseline before they're used.
- Rules and a model are combined because each catches different errors. A time-series model was tested and left out because it added 1,065 low-precision alerts.
- Model features use training-window statistics only. Settings are chosen on a dev window and results reported on a held-out test window.

## Repository layout

```
data_gen/    synthetic GL, FP&A layer (budget, owner forecasts, drivers) and seeded events
ingest/      loading into Snowflake
dbt/         staging, intermediate and mart models with tests
ml/          anomaly detection (rules + IsolationForest) and forecasting
snowflake/   Snowflake ML and SQL
ai/, eval/   experimental LLM commentary and Q&A, with evaluation results
tests/       pytest
docs/        system design
.github/     CI: lint and pytest on every push; optional dbt build into a per-run Snowflake schema that is dropped afterwards
```

## Running it

1. Install: `pip install -e .`
2. Generate data: see `data_gen/`
3. Load and build: see `ingest/` and `dbt/` (needs Snowflake credentials)
4. Run tests: `pytest`

## Tech

Snowflake, Snowflake ML, dbt, Python (pandas, scikit-learn), GitHub Actions.
