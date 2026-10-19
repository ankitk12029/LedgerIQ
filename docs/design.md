# LedgerIQ: Finance Analytics & AI on Snowflake — FP&A-led system design

All ledger data is **synthetic**. SEC data is public. This is a self-built portfolio project, not production work.

## 1. Framing: who this serves and what they decide

LedgerIQ is the analytics layer an FP&A team would want sitting between the ERP/EDW and the monthly business review. It is designed around five questions an FP&A lead asks every cycle, not around the technologies in the job description.

| # | Finance question | Cadence | LedgerIQ answer | Technique |
|---|---|---|---|---|
| 1 | Can I trust the close numbers? | Daily during close | Controls and anomaly queue for ledger items | dbt tests (rules) + Snowflake ANOMALY_DETECTION + IsolationForest |
| 2 | Are we on plan, and why not? | Monthly | Budget vs actual variance with a driver bridge and draft flux commentary | Deterministic SQL + Cortex COMPLETE to narrate |
| 3 | Where will we land? | Monthly / quarterly | Rolling forecast by cost center with interval, accuracy tracked against the baseline | Snowflake ML FORECAST vs naive and seasonal-naive |
| 4 | What is happening to cash? | Weekly | AP/AR aging, DPO/DSO, expected collections and payments | SQL marts + simple collections model |
| 5 | How do we compare, and what did the filings say? | Quarterly | Peer KPI benchmarks and cited answers from 10-Ks | XBRL marts + Cortex Search RAG |

**Design principles (these are the answers to "how do you keep AI safe in finance"):**

1. **Numbers are computed, never generated.** SQL produces every figure. The LLM only turns computed facts into prose or retrieves cited text. If the LLM never does arithmetic, it cannot hallucinate a variance.
2. **ML must beat a baseline to ship.** Every model is shown next to a naive baseline. If it does not win, the report says so and the rule or baseline stays in place.
3. **Human in the loop for anything that changes a number or goes to an executive.** Anomalies are a review queue with accept/reject, not auto-adjustments. Commentary is a draft with an approve step.
4. **Auditability.** Every AI output is logged with inputs, model, prompt version and timestamp. Every metric traces through dbt lineage to a source table.
5. **Cost-aware.** XSMALL warehouse, resource monitor, cached Cortex results, sampled batches.

## 2. Gaps in the current data (fix in Phase 1 before building further)

The generator produces a good transactional ledger (110K manual JE lines, 80K AP lines, 60K AR lines, 20 cost centers, 23 accounts) but an FP&A analyst cannot do FP&A without a plan. Add:

| New table | Why FP&A needs it | How to generate (synthetic, seeded) |
|---|---|---|
| `fct_budget` (period, account_id, cost_center_id, budget_amount, version) | Variance analysis is meaningless without a plan | Prior-year actuals x planned growth x seasonality, with a deliberate bias (e.g. R&D over-spends, Sales under-spends) so the story is findable |
| `fct_forecast_submission` (period, cost_center_id, owner_forecast, submitted_on) | Lets you measure whether ML beats the human forecast, a real FP&A question | Budget plus noise plus optimism bias |
| `dim_period` (period, fiscal_year, fiscal_quarter, close_date, is_closed) | Close calendar drives the out-of-period test and the "days to close" KPI | Derive from config `period_close_offset_days` |
| `dim_account_hierarchy` (account_id, pnl_line, statement) and `dim_cost_center_hierarchy` (cost_center_id, function, region) | Rollups for the P&L view and for slicing by function and region | Static mapping; cost center names already encode function and region |
| `fct_driver` (period, cost_center_id, headcount, units_sold) | Lets variance be split into volume vs rate/price | Light synthetic series tied to payroll and revenue |

Also add **seeded business events** to the data so the variance story has ground truth: one cost center with a mid-year hiring surge, one vendor price increase, one one-off legal settlement. Record them in the manifest the same way defects are recorded. Evaluation can then check whether the commentary identifies them.

## 3. Layered architecture (what each layer may do)

| Layer | Contents | Rule |
|---|---|---|
| RAW | Files as received, plus load metadata | No transformation |
| STAGING | Typed, renamed, deduped by key, null handling | No business logic, no joins across sources |
| INTERMEDIATE | `int_ap_gl_reconciliation`, `int_period_close_flags`, `int_invoice_duplicates_candidates`, `int_budget_vs_actual` | Joins and reconciliation logic; reusable, not for end users |
| MARTS | Facts, dims and KPIs below | Business definitions live here and only here |
| ML / AI | Model outputs, Cortex results, RAG logs | Written by jobs, versioned, never read back as truth by marts |
| EVAL | Test failures, eval runs, model versions | Append-only |

### Marts, defined by FP&A metrics

- `fct_gl_monthly`: account x cost center x period actuals, sign-normalised by account type.
- `fct_pnl_monthly`: P&L by line (revenue, COGS, gross margin, opex by function, operating income) with margin ratios.
- `fct_budget_vs_actual`: actual, budget, variance $, variance %, favourable/unfavourable flag (sign depends on revenue vs expense), YTD and full-year outlook.
- `fct_variance_bridge`: decomposes each material variance into volume (driver), rate/price, and one-off components.
- `fct_spend_by_cost_center`: monthly spend for forecast input.
- `fct_forecast_accuracy`: MAPE, WAPE and bias by series and horizon, for ML, naive, and owner forecast.
- `fct_ap_aging`, `fct_ar_aging`: buckets (current, 1-30, 31-60, 61-90, 90+), DPO, DSO.
- `fct_close_health`: days from period end to close, number of late postings, open exceptions.
- `fct_depreciation_schedule`: monthly depreciation by asset and a reconciliation to account 6800.
- `mart_sec_kpis`: gross margin, operating margin, revenue growth, asset turnover per company-year.

**Materiality rule (important and very FP&A):** commentary is generated only where `abs(variance) >= max(5% of budget, $X)`. Otherwise the output is noise, and finance readers stop trusting it.

## 4. Use cases in detail

### U1. Ledger controls (close-time trust)
- **Layer A, rules (dbt):** duplicate AP, debits = credits per document, posting after close, missing cost center, AP vs GL mismatch, round amounts near approval limits [5K, 10K, 25K, 50K].
- **Layer B, ML:** Snowflake ANOMALY_DETECTION on daily amount per account; IsolationForest on row-level features (amount z-score by account, day of week, days since vendor's last invoice, round-number flag, proximity to approval limit).
- **Output:** one `ML.ANOMALY_QUEUE` table with defect hypothesis, score, source record and status (open / confirmed / dismissed).
- **Evaluation:** precision and recall per defect type, reporting which layer caught what. Expect rules to win on structural defects and ML to win on outliers. Report that honestly.
- **FP&A framing:** the metric is *reviewer hours saved per close* (flagged items needing review vs a full sample), with the review-queue size shown at each score threshold.

### U2. Variance analysis and flux commentary
- SQL builds the variance table and bridge. A materiality filter selects rows.
- For each material row, build a **fact packet** (JSON): account, cost center, period, actual, budget, prior period, prior year, top 3 vendors or entries by contribution, driver change, any open anomalies.
- Cortex COMPLETE receives only the fact packet with an instruction like "Write 2 sentences for a CFO. Use only the numbers provided. Do not speculate on causes not in the facts." Output is stored in `AI.VARIANCE_COMMENTARY` with prompt version, model, and `status = draft`.
- **Guardrail check:** a post-processing step extracts every number from the commentary and verifies it appears in the fact packet. Failures are rejected and flagged.
- **Evaluation:** against the seeded business events: did the commentary name the hiring surge, the price increase and the settlement? Also report the number-check pass rate.

### U3. Forecasting
- Series: monthly spend by cost center (20 series), plus revenue by account and total opex.
- Holdout: the last 3 months, per spec. Add **rolling-origin backtests** (e.g. 4 forecast origins at 3-month horizon) because a single holdout is too noisy to support a claim.
- Compare four forecasts: naive, seasonal naive, Snowflake FORECAST, and the synthetic owner forecast.
- Metrics: MAPE, WAPE (more robust when series are small), bias (over vs under forecasting matters to finance), interval coverage (does the 90% interval cover 90%?).
- Report by horizon (month 1, 2, 3) and note where it fails (e.g. one-off events are not forecastable).

### U4. Working capital and cash
- AR: aging, DSO, share of balance 60+ days, top customer concentration.
- AP: aging, DPO, early-payment discount missed, upcoming 30-day payment schedule by due date.
- Simple collections model (logistic regression or gradient boosting in Snowpark): probability an open AR invoice is paid late, using customer segment, amount, payment history. Compare to a "pay history by segment" baseline. Use output for a 30/60/90-day expected cash receipts view.
- Optional, only if time remains.

### U5. Filings intelligence
- **Structured:** XBRL facts feed `mart_sec_kpis` for peer benchmarking (ISRG vs MDT vs ABT on margins, growth, R&D intensity if the tag is available).
- **Unstructured:** Cortex CLASSIFY_TEXT on risk-factor chunks, SUMMARIZE on MD&A, and Cortex Search RAG with filters on company, year and section.
- **RAG controls:** answer only from retrieved context, cite chunk ids, decline when unsure, log everything. Numeric questions are answered from `sec_facts` via SQL where possible instead of from text, because it is exact. Route: numeric question -> structured lookup; qualitative question -> RAG.
- **Evaluation:** 30-50 questions including 5 unanswerable; grade answer correctness, citation correctness and correct refusal.

### U6. Natural-language analytics (stretch)
- Cortex Analyst with a semantic model over `fct_pnl_monthly`, `fct_budget_vs_actual` and aging marts. Metrics defined once in the semantic model (gross margin, DSO, etc.) so the answer matches the dashboard.
- Only after U1-U5 and evaluation are done.

## 5. Stakeholder experience (Streamlit)

Build the app around finance workflows, not around technologies.

| Page | Primary user | Content |
|---|---|---|
| Executive summary | CFO / VP Finance | Revenue, operating income, gross margin vs plan and prior year; top 5 variances with draft commentary; forecast outlook |
| Close cockpit | Controller / accounting | Days to close, open exceptions by type, anomaly queue with accept/reject, test pass rate |
| Variance explorer | FP&A analyst | Filter by function / region / period, drill from P&L line to account to entries, bridge chart, approve or edit commentary |
| Forecast | FP&A analyst | Actual vs ML vs owner forecast, interval, accuracy table and bias |
| Working capital | Treasury / AR / AP | Aging, DSO/DPO, expected cash |
| Ask the filings | Strategy / FP&A | RAG Q&A with citations and feedback buttons |
| Methodology and limits | Everyone | Plain-language explanation, synthetic-data disclosure, what AI does and does not do |

Tableau Public: build one dashboard on the P&L and budget-vs-actual marts. It mirrors what an EDW-fed finance dashboard looks like and covers the JD's Tableau line.

## 6. Governance, monitoring, versioning

- **Access:** LIQ_DEV (build), LIQ_ANALYST (read marts), plus an LIQ_CONTROLLER role that can read the anomaly queue. Dynamic masking on `dim_vendor.bank_account` for everyone except a privileged role.
- **Tags:** classify columns (e.g. `PII`, `FINANCIAL_CONFIDENTIAL`, `PUBLIC`); document in `docs/governance.md`.
- **Data SLAs:** e.g. marts refreshed by close day 2, test pass rate >= 99%, zero unresolved severity-error tests.
- **Model monitoring:** weekly evaluation writes MAPE, bias, anomaly recall, RAG accuracy to `EVAL.EVAL_RUNS`; alert on threshold breach. Forecast drift is tracked by comparing recent backtest error to the training-period error.
- **Versioning:** `EVAL.MODEL_VERSIONS` (model, git_sha, params, metrics); prompt templates in the repo with a version string logged on each call; git tags per release.
- **Responsible AI:** documented hallucination controls (computed facts, number check, cite-or-decline), reviewer approval for commentary and anomaly dispositions, an explicit list of what the system must not do (post entries, change forecasts, make the call on materiality).

## 7. What changes the build plan

Compared with the original spec, adjust like this:

1. **Add to Phase 1:** `fct_budget`, `fct_forecast_submission`, `dim_period`, hierarchies, `fct_driver`, and the seeded business events. This is about half a day and it is the biggest upgrade for FP&A credibility.
2. **Phase 3:** add the budget-vs-actual, P&L, bridge and close-health marts. Custom tests: budget sums to annual total; P&L total equals GL total; variance sign convention; hierarchy covers every account.
3. **Phase 5:** add rolling-origin backtests, WAPE, bias and interval coverage; compare against the owner forecast.
4. **Phase 6:** add variance commentary with the number-check guardrail ahead of the optional Analyst work.
5. **Phase 8:** add three metrics: commentary event-recall, commentary number-check pass rate, and forecast bias.
6. **Resume line:** lead with the finance outcome (forecast accuracy against plan, share of seeded errors caught, commentary draft coverage), not the tooling.

## 8. Interview framing (FP&A lens)

- "I started from the five questions a finance lead asks each cycle and chose the lightest technique that answers each one."
- "The LLM never calculates. SQL produces the numbers, a check verifies the prose against them, and a human approves."
- "Each model sits next to a baseline and a human forecast, so the claim is 'better than what finance does today', not 'AI works'."
- "I can walk any KPI on the dashboard back through marts, intermediate and staging to the raw file, and I have two cases where I broke it on purpose and traced it."
- "Known limits: synthetic data is cleaner than real SAP data, the eval sets are small, and there is a single-region trial."
