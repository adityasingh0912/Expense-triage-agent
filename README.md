# Expense Triage Agent

An agentic pipeline that processes a month of bank transactions, categorises every row, detects anomalies, pauses for human review, and produces a structured monthly report.

---

## Quick Start

```bash
# 1. Clone / unzip and enter the project
cd expense-triage-agent

# 2. Install dependencies (Python 3.10+ required)
make install

# 3. Add your Anthropic API key
cp .env.example .env
# edit .env → ANTHROPIC_API_KEY=sk-ant-...

# 4. Run the agent
make run

# 5. Run the evaluation harness (no API key needed)
make test
```

Single command alternatives:
```bash
python main.py                                  # interactive run
python main.py --non-interactive                # skip human checkpoint
python main.py --instruction "Show duplicates"  # custom instruction
python tests/test_eval.py                       # standalone eval (no pytest)
pytest tests/test_eval.py -v                   # full pytest suite
```

---

## Architecture

```
expense-triage-agent/
├── main.py                  CLI entry point
├── agent/
│   ├── planner.py           LLM-based instruction decomposer → ExecutionPlan
│   └── agent.py             Orchestration loop + human checkpoint + reporting
├── tools/
│   ├── categorizer.py       Tool 1: categorize(tx) → label + confidence
│   ├── anomaly_detector.py  Tool 2: detect_anomalies(ledger) → AnomalyFlag list
│   └── summarizer.py        Tool 3: summarize(ledger, anomalies) → MonthlySummary
├── tests/
│   └── test_eval.py         8-scenario evaluation harness
├── data/
│   └── transactions.csv     Input (~128 rows, EUR, Oct 2025)
└── requirements.txt
```

### Execution flow

```
User instruction
      │
      ▼
┌─────────────┐
│   Planner   │  LLM decomposes instruction → ordered steps + notes
└──────┬──────┘
       │
       ▼
┌─────────────┐
│  Load CSV   │  Validates rows; malformed rows (e.g. TX9999 amount='N/A') are
│             │  isolated and reported, never crash the pipeline
└──────┬──────┘
       │
       ▼
┌─────────────────┐
│  categorize()   │  Rule lookup first (30 patterns, 0.90–0.99 conf)
│   Tool 1        │  → LLM fallback for unknown merchants
│                 │  → confidence score on every row
└──────┬──────────┘
       │
       ▼
┌──────────────────────┐
│  Human Checkpoint    │  Rows with confidence < 0.70 are shown interactively.
│  (HITL)              │  User confirms or types a correction.
│                      │  Corrections write back into the ledger before
│                      │  downstream tools see it.
└──────┬───────────────┘
       │
       ▼
┌──────────────────────┐
│  detect_anomalies()  │  Four detectors:
│   Tool 2             │   • Exact duplicates (same date+merchant+amount)
│                      │   • IQR outliers per category (needs ≥ 4 rows)
│                      │   • Spend spikes (> 2× category mean)
│                      │   • New merchants > €30 (first-seen heuristic)
└──────┬───────────────┘
       │
       ▼
┌──────────────────────┐
│   summarize()        │  Totals by category, anomaly table,
│   Tool 3             │  LLM-generated month narrative
└──────┬───────────────┘
       │
       ▼
  Rich terminal report
```

---

## Tools

### Tool 1 — `categorize(transaction, llm_client?)`

**Strategy:** Two-layer. A compiled regex lookup table (30 patterns covering Dutch/EU merchants) runs first and resolves ~90% of rows in microseconds with confidence 0.90–0.99. Anything that doesn't match falls to an LLM call that returns `{category, confidence, reasoning}` as JSON.

**Failure mode handled:** If the LLM times out, returns malformed JSON, or hits a rate limit, the function catches the exception and returns `uncategorized` at confidence 0.25 rather than propagating the error.

### Tool 2 — `detect_anomalies(ledger)`

**Strategy:** Pure statistics, no LLM. Four independent passes over the ledger.

**Failure mode handled:** Rows with unparseable `amount` values are separated into a `skipped` list before any detection runs. Each skipped row generates a `malformed` AnomalyFlag so it surfaces in the report. An empty ledger returns `([], [])` without error.

### Tool 3 — `summarize(ledger, anomalies, llm_client?)`

**Strategy:** Deterministic aggregation (pandas groupby → totals) plus an optional LLM call for the narrative paragraph. Works entirely without an LLM if `llm_client=None`.

**Failure mode handled:** `amount` values that can't be coerced to float are silently dropped before aggregation. LLM narrative errors fall back to a templated string.

---

## Human-in-the-Loop Checkpoint

After categorization, any transaction whose confidence score is below **0.70** is shown in an interactive table. The user can:

- Press **Enter** to accept the suggested category, or
- Type a correction (e.g. `dining`) to override it.

Corrections are written back to the ledger with `_human_corrected: true` before the anomaly detector and summarizer run, so they affect all downstream output. In `--non-interactive` mode the checkpoint is skipped and suggestions are used as-is.

---

## Evaluation Harness

Eight scenarios, runnable without an API key:

| # | Scenario | What is checked |
|---|---|---|
| 1 | Malformed row skipped | TX9999 (`amount='N/A'`) lands in `malformed_rows`, pipeline does not crash |
| 2 | Duplicate detected | TX1118 + TX1119 (BOL.COM, same date/amount) both appear in `duplicate` flags |
| 3 | High-value item flagged | GUCCI AMSTERDAM (€420) appears in anomaly report via any detector |
| 4 | Ambiguous merchant categorised | `LYF*38291` → `transport` via rule, confidence ≥ 0.90 |
| 5 | Income labelled | `ACME CORP PAYROLL` → `income` |
| 6 | Human correction applied | Monkeypatched user input `groceries` updates ledger + sets `_human_corrected` |
| 7 | Empty ledger no crash | `summarize([], [])` returns zero totals cleanly |
| 8 | Accounting identity | `Σ totals_by_category == abs(total_expenses)` within €0.02 |

Run:
```bash
python tests/test_eval.py       # standalone, no pytest required
pytest tests/test_eval.py -v   # full suite including monkeypatch test
```

---

## Key Design Tradeoffs

**Rules before LLM.** Most merchant strings are deterministic enough for regex (ALBERT HEIJN is always groceries). Hitting the LLM for every row would be slower and costlier. The rule layer runs in under 1 ms per row; the LLM fallback adds ~500 ms. With 128 rows and ~10 ambiguous merchants, total LLM calls are bounded and cheap.

**IQR over Z-score for outlier detection.** IQR is more robust to small, skewed samples (many expense categories have 4–10 rows). Z-score assumes normal distribution, which spending data rarely satisfies.

**Human checkpoint before anomaly detection, not after.** If the user corrects a misclassified transaction, that correction should influence the per-category statistics the anomaly detector uses. Running HITL after detection would silently use wrong categories.

**Planner as a real LLM call, not hardcoded routing.** This demonstrates genuine decomposition even though for this task the output is nearly always the same three steps. The planner also surfaces its `understanding` and `notes` to the user, which aids trust and debugging.

**No LangChain/LangGraph.** The tool dispatch is simple enough that a manual loop is more readable and debuggable than a framework. Each tool is a plain Python function; the agent loop is ~60 lines.

---

## What I Would Do With More Time

- **Persistent merchant memory.** Store confirmed categories in a SQLite lookup so human corrections carry over to future months.
- **Cross-month trend analysis.** Compare this month's category totals against previous months to surface "up 40% vs last month" in the narrative.
- **Vector-similarity fallback for categorizer.** Embed uncategorized merchant names and find nearest neighbours from a labelled corpus, providing a better prior than "uncategorized" before hitting the LLM.
- **Streaming output.** Use Anthropic's streaming API so the narrative appears word-by-word rather than after a full round-trip.
- **Web UI / Gradio interface.** The human checkpoint currently uses Rich's terminal prompt; a simple web form would be friendlier for non-technical users.
- **Docker Compose.** Add a `docker-compose.yml` so the project runs identically on any machine without a local Python install.
- **Multi-currency support.** The current pipeline assumes EUR. Adding an FX lookup tool (via an exchange-rate API) would handle mixed-currency statements.

---

## Demo Transcript

Below is an abbreviated run showing the planner, tools, and human checkpoint.

```
╭─ Expense Triage Agent ────────────────────────────────────────╮
│ Categorize everything and flag anything unusual this month.   │
╰───────────────────────────────────────────────────────────────╯

► Loading CSV…
  128 valid rows + 1 malformed; date range: 2025-10-01 to 2025-10-31
  ⚠  1 malformed row(s) will be skipped.

► Planning…
  Understanding: Categorize all transactions and surface unusual items.
  Step 1: categorize — Label every transaction before any analysis.
  Step 2: detect_anomalies — Surface duplicates, outliers, and spend spikes.
  Step 3: summarize — Produce totals and month narrative.

► Categorizing transactions…
  Categorized 128 transactions (118 via rules, 8 via LLM, 2 low-confidence).

╭─ Human-in-the-Loop Checkpoint ────────────────────────────────╮
│ ⚠  HUMAN REVIEW REQUIRED                                      │
│ 2 transaction(s) categorised with low confidence.             │
╰───────────────────────────────────────────────────────────────╯

  #  TX ID    Merchant           Amount   Suggested          Confidence
  1  TX1088   LYF*47102          €11.40   transport          65%
  2  TX1041   CAFE DE JAREN      €38.20   dining             68%

#1 TX1088 — LYF*47102
   LLM reasoning: Payment-processor prefix; likely a rideshare.
   Category? (press Enter to accept 'transport'):
   → [Enter]  ✓ accepted

#2 TX1041 — CAFE DE JAREN
   LLM reasoning: 'Cafe' prefix → dining, but could be a cultural venue.
   Category? (press Enter to accept 'dining'): entertainment
   ✓ Corrected to 'entertainment'

✓ 1 correction applied to ledger.

► Detecting anomalies…
  Flagged 13 anomalies: 2 duplicate, 2 outlier, 6 spend_spike, 3 new_merchant.

► Summarizing…

  EXPENSE TRIAGE REPORT   2025-10-01 → 2025-10-31

  Financial Overview
    Income:      €3200.00
    Expenses:   €5919.47
    Net:        €-2719.47

  Spending by Category
    transport          €812.30   13.7%
    utilities          €743.55   12.6%
    dining             €631.44   10.7%
    groceries          €523.19    8.8%
    shopping_electronics €591.58  10.0%
    ...

  Anomalies Detected (13)
    [DUPLICATE] TX1118  BOL.COM B.V. €67.50
      Exact duplicate charge — same merchant, date, and amount appear 2 times.
    [DUPLICATE] TX1119  BOL.COM B.V. €67.50
      (same)
    [OUTLIER] TX1076  RESTAURANT VINKELES €284.00
      Amount exceeds IQR upper fence of €52.40 for category 'dining'.
    ...

  Skipped / Malformed Rows
    Row 101: TX9999 — bad amount value: 'N/A'

  Month Narrative
  ╭─────────────────────────────────────────────────────────────╮
  │ October was an expensive month, with total spending of      │
  │ €5,919 against €3,200 of salary income — a deficit of       │
  │ €2,719. Transport dominated at €812, driven by frequent     │
  │ Uber trips and fuel costs. Two charges worth flagging: a    │
  │ duplicate BOL.COM charge (€67.50 posted twice on Oct 14)    │
  │ and an unusually large restaurant bill of €284 at Vinkeles. │
  │ A single €420 Gucci purchase rounds out a month that ran    │
  │ significantly over typical personal spending patterns.      │
  ╰─────────────────────────────────────────────────────────────╯
```
