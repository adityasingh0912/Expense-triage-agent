# Demo Transcript — Expense Triage Agent

Three example runs demonstrating agent reasoning, tool calls, and the human-in-the-loop checkpoint.

---

## Run 1 — Full Flow (categorize + anomalies + summary)

```
python main.py
```

```
╭────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────╮
│ Expense Triage Agent                                                                                                   │
│ Categorize everything and flag anything unusual this month.                                                            │
╰────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────╯
► Loading CSV…
  127 valid rows + 1 malformed; columns: transaction_id, date, merchant, description, amount, currency, account; date
range: 2025-10-01 to 2025-10-31
  ⚠  1 malformed row(s) will be skipped.

► Planning…
  Understanding: The user wants to categorize all transactions and flag any unusual activity for the month of October 2025.
  Step 1: categorize — Categorization is necessary before detecting anomalies to provide a basis for comparison.
  Step 2: detect_anomalies — The user requested to flag anything unusual, which requires detecting anomalies after categorization.
  Step 3: summarize — Although not explicitly stated, summarizing the results will provide an overview of the categorization and anomalies detected.
  Notes: Review low-confidence categorizations after step 1 and proceed with caution when analyzing anomalies.

► Categorizing transactions…
  Categorized 127 transactions (127 via rules, 0 via LLM, 2 low-confidence).

╭───────────────────────────────────────────── Human-in-the-Loop Checkpoint ─────────────────────────────────────────────╮
│ ⚠  HUMAN REVIEW REQUIRED                                                                                               │
│ 2 transaction(s) were categorised with low confidence.                                                                 │
│ Please confirm or correct each one.                                                                                    │
╰────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────╯
╭──────┬──────────┬────────────────────────┬────────────┬────────────────────────┬─────────────╮
│ #    │ TX ID    │ Merchant               │     Amount │ Suggested              │  Confidence │
├──────┼──────────┼────────────────────────┼────────────┼────────────────────────┼─────────────┤
│ 1    │ TX1121   │ LYF*38291              │     €18.40 │ transport              │         68% │
│ 2    │ TX1122   │ LYF*47102              │     €22.10 │ transport              │         68% │
╰──────┴──────────┴────────────────────────┴────────────┴────────────────────────┴─────────────╯

#1 TX1121 — LYF*38291
   Category? (press Enter to accept 'transport', or type correction) (): [Enter]

#2 TX1122 — LYF*47102
   Category? (press Enter to accept 'transport', or type correction) (): [Enter]

✓ All suggestions accepted.

► Detecting anomalies…
  Flagged 5 anomalies: 2 duplicate, 2 outlier, 1 new_merchant.

► Summarizing…

  EXPENSE TRIAGE REPORT        2025-10-01 → 2025-10-31

  Financial Overview
    Income:    €   3200.00
    Expenses:  €   5919.47
    Net:       €  -2719.47
    Accounts:  NL44RABO0123456789, NL91INGB0987654321
    Transactions processed: 127

  Spending by Category
    utilities              €1189.02    20.1%
    groceries               €899.28    15.2%
    transport               €836.36    14.1%
    dining                  €777.83    13.1%
    shopping_general        €719.98    12.2%
    shopping_electronics    €700.30    11.8%
    shopping_clothing       €420.00     7.1%
    health_pharmacy         €148.73     2.5%
    entertainment           €115.82     2.0%
    subscriptions           €112.15     1.9%

  Anomalies Detected (5)
    [DUPLICATE] TX1118 BOL.COM B.V. €67.50
      Exact duplicate charge — same merchant, date, and amount (€67.50) appear 2 times.
    [DUPLICATE] TX1119 BOL.COM B.V. €67.50
      Exact duplicate charge — same merchant, date, and amount (€67.50) appear 2 times.
    [OUTLIER] TX1120 RESTAURANT VINKELES €284.00
      Amount €284.00 exceeds the IQR upper fence of €58.87 for category 'dining' (median €28.91).
    [OUTLIER] TX1031 SHELL TANKSTATION €94.85
      Amount €94.85 exceeds the IQR upper fence of €92.18 for category 'transport' (median €20.79).
    [NEW_MERCHANT] TX1123 GUCCI AMSTERDAM €420.00
      'GUCCI AMSTERDAM' appears only once this month (€420.00). May warrant review.

  Skipped / Malformed Rows
    Row 100: TX9999 — bad amount value: 'N/A'

  Month Narrative
    This month's spending was marked by a significant deficit of €2719.47, with total expenses exceeding
    income by a substantial margin. Notable patterns include high spending on utilities, groceries, and
    transport, which together accounted for over half of total expenses. Concerns arise from duplicate
    charges from BOL.COM B.V. (€67.50 posted twice on the same date) and an outlier dining expense of
    €284.00 at Restaurant Vinkeles, which far exceeds the typical spend in that category. A single €420.00
    purchase at GUCCI AMSTERDAM also warrants review as a first-time merchant. Overall, the large deficit
    and irregular transactions suggest a need for closer monitoring of discretionary spending.
```

---

## Run 2 — Planner Routes Differently (duplicates only)

Demonstrates that the planner interprets the instruction and filters tool output accordingly.

```
python main.py --instruction "only flag duplicates and summarize"
```

```
╭────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────╮
│ Expense Triage Agent                                                                                                   │
│ only flag duplicates and summarize                                                                                     │
╰────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────╯
► Loading CSV…
  127 valid rows + 1 malformed; date range: 2025-10-01 to 2025-10-31
  ⚠  1 malformed row(s) will be skipped.

► Planning…
  Understanding: The user wants to flag only duplicates and generate a summary report.
  Step 1: categorize — Categorization must run before other tools.
  Step 2: detect_anomalies — The user wants to flag duplicates, which requires anomaly detection.
  Step 3: summarize — The user wants a summary report.
  Notes: Watch for low-confidence categorizations.

► Categorizing transactions…
  Categorized 127 transactions (127 via rules, 0 via LLM, 2 low-confidence).

[Human checkpoint — LYF* merchants confirmed as transport]

► Detecting anomalies…
  Filter active: showing only duplicate
  Flagged 2 anomalies: 2 duplicate.

► Summarizing…

  Anomalies Detected (2)
    [DUPLICATE] TX1118 BOL.COM B.V. €67.50
      Exact duplicate charge — same merchant, date, and amount (€67.50) appear 2 times.
    [DUPLICATE] TX1119 BOL.COM B.V. €67.50
      Exact duplicate charge — same merchant, date, and amount (€67.50) appear 2 times.

  Month Narrative
    This month's spending resulted in a deficit of €2719.47. Utilities and groceries were the largest
    expense categories. A concerning pattern is duplicate charges from BOL.COM B.V. totalling €135,
    which should be investigated and potentially refunded.
```

---

## Run 3 — Evaluation Harness (7/7 pass)

```
python tests/test_eval.py
```

```
==============================================================
  EXPENSE TRIAGE AGENT — EVALUATION HARNESS
==============================================================
  ✓ Malformed row TX9999 skipped with bad_amount='N/A'
[PASS] Malformed row skipped gracefully

  ✓ Duplicates flagged: {'TX1119', 'TX1118'}
[PASS] Duplicate transactions detected

  ✓ GUCCI AMSTERDAM flagged: new_merchant / low (€420)
[PASS] Outlier (GUCCI €420) flagged

  ✓ LYF*38291 → transport (68%)
[PASS] LYF* ambiguous merchant categorised

  ✓ PAYROLL → income (99%)
[PASS] Income row labelled correctly

  ✓ Empty ledger → summary returned cleanly (net=0.0)
[PASS] Empty ledger → summarize no crash

  ✓ Category totals (€5919.47) match total_expenses (€5919.47)
[PASS] Category totals accounting check

==============================================================
  Results: 7 passed, 0 failed
==============================================================
```
