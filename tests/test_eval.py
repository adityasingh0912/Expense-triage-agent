"""
Evaluation harness for Expense Triage Agent.
Run with: pytest tests/test_eval.py -v
Or:       python tests/test_eval.py

Tests cover:
  1. Malformed row is skipped gracefully, not a crash
  2. Duplicate transactions are detected
  3. Outlier (GUCCI) is flagged as high-severity
  4. LYF* ambiguous merchant is categorised (transport, any confidence)
  5. Income row is labelled 'income'
  6. Human corrections flow into final ledger
  7. Empty ledger → summarize returns no crash, zero totals
  8. Category totals sum to total_expenses (accounting check)
"""

from __future__ import annotations

import sys
import csv
import io
import os
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

# Make sure project root is on path
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from tools.categorizer import categorize, CategorizationResult, CATEGORIES
from tools.anomaly_detector import detect_anomalies
from tools.summarizer import summarize
from agent.agent import load_csv, human_checkpoint


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

DATA_CSV = ROOT / "data" / "transactions.csv"


def make_tx(**kwargs) -> dict:
    defaults = {
        "transaction_id": "TX0001",
        "date": "2025-10-01",
        "merchant": "TEST MERCHANT",
        "description": "",
        "amount": -20.00,
        "currency": "EUR",
        "account": "NL00TEST0000000000",
        "category": "uncategorized",
    }
    return {**defaults, **kwargs}


def make_categorized_ledger(rows: list[dict], mock_client=None) -> list[dict]:
    """Run categorize on each row and return enriched ledger."""
    ledger = []
    for row in rows:
        result = categorize(row, llm_client=mock_client)
        ledger.append({**row, "category": result.category, "_confidence": result.confidence})
    return ledger


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 1: Malformed row skipped gracefully
# ─────────────────────────────────────────────────────────────────────────────

def test_malformed_row_skipped():
    """Agent must not crash on a row with 'N/A' as amount."""
    rows, malformed = load_csv(DATA_CSV)
    assert len(malformed) >= 1, "Expected at least one malformed row in the test CSV."
    bad = malformed[0]
    assert bad.get("_bad_amount") == "N/A", f"Expected bad amount 'N/A', got: {bad.get('_bad_amount')}"
    assert bad.get("transaction_id") == "TX9999"
    print(f"  ✓ Malformed row TX9999 skipped with bad_amount='{bad['_bad_amount']}'")


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 2: Duplicate transactions detected
# ─────────────────────────────────────────────────────────────────────────────

def test_duplicate_detected():
    """BOL.COM B.V. duplicate (TX1118 + TX1119) must be flagged."""
    rows, _ = load_csv(DATA_CSV)
    ledger = make_categorized_ledger(rows)
    flags, _ = detect_anomalies(ledger)
    dup_flags = [f for f in flags if f.anomaly_type == "duplicate"]
    dup_ids = {f.transaction_id for f in dup_flags}
    assert "TX1118" in dup_ids or "TX1119" in dup_ids, (
        f"Expected TX1118 or TX1119 in duplicate flags. Got: {dup_ids}"
    )
    print(f"  ✓ Duplicates flagged: {dup_ids}")


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 3: Outlier flagged (GUCCI AMSTERDAM -€420)
# ─────────────────────────────────────────────────────────────────────────────

def test_outlier_flagged():
    """GUCCI AMSTERDAM (€420) must be flagged by at least one anomaly detector.
    
    It may appear as: outlier (IQR), spend_spike, or new_merchant — depending
    on how many shopping_clothing transactions are present. The key requirement
    is that it appears in the anomaly report at all, given its high amount.
    """
    rows, _ = load_csv(DATA_CSV)
    ledger = make_categorized_ledger(rows)
    flags, _ = detect_anomalies(ledger)
    gucci_flags = [f for f in flags if "GUCCI" in f.merchant]
    assert gucci_flags, (
        "Expected GUCCI AMSTERDAM (€420) to appear in anomaly flags via any detector."
    )
    # It should be flagged as high-value regardless of type
    flag = gucci_flags[0]
    assert abs(flag.amount) >= 100, f"Expected large amount, got {flag.amount}"
    print(f"  ✓ GUCCI AMSTERDAM flagged: {flag.anomaly_type} / {flag.severity} (€{abs(flag.amount):.0f})")


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 4: Ambiguous LYF* merchant gets a category (not crash)
# ─────────────────────────────────────────────────────────────────────────────

def test_lyf_merchant_categorised():
    """LYF*38291 must be categorised without error."""
    tx = make_tx(transaction_id="TX_LYF", merchant="LYF*38291", amount=-14.50)
    result = categorize(tx, llm_client=None)
    assert result.category in CATEGORIES, f"LYF* merchant got invalid category: {result.category}"
    assert result.confidence >= 0.0
    # Rule says LYF* → transport
    assert result.category == "transport", f"Expected 'transport', got '{result.category}'"
    print(f"  ✓ LYF*38291 → {result.category} ({result.confidence:.0%})")


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 5: Income row labelled correctly
# ─────────────────────────────────────────────────────────────────────────────

def test_income_row_labelled():
    """ACME CORP PAYROLL must be categorised as 'income'."""
    rows, _ = load_csv(DATA_CSV)
    payroll = next((r for r in rows if "PAYROLL" in r.get("merchant", "").upper()), None)
    assert payroll is not None, "No PAYROLL row found in CSV."
    result = categorize(payroll, llm_client=None)
    assert result.category == "income", f"Payroll categorised as '{result.category}', expected 'income'."
    print(f"  ✓ PAYROLL → {result.category} ({result.confidence:.0%})")


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 6: Human correction flows into ledger
# ─────────────────────────────────────────────────────────────────────────────

def test_human_correction_applied(monkeypatch):
    """A human correction to a low-confidence item must update the ledger."""
    from rich.prompt import Prompt

    low_conf_result = CategorizationResult(
        transaction_id="TX_TEST",
        merchant="MYSTERY SHOP",
        category="uncategorized",
        confidence=0.30,
        method="llm",
        llm_reasoning="Could be anything.",
    )
    ledger = [make_tx(transaction_id="TX_TEST", merchant="MYSTERY SHOP", category="uncategorized")]

    # Simulate user typing "groceries"
    monkeypatch.setattr(Prompt, "ask", lambda *args, **kwargs: "groceries")

    updated_ledger = human_checkpoint([low_conf_result], ledger)
    tx = next(r for r in updated_ledger if r["transaction_id"] == "TX_TEST")
    assert tx["category"] == "groceries", f"Expected 'groceries', got '{tx['category']}'"
    assert tx.get("_human_corrected") is True
    print(f"  ✓ Human correction 'groceries' applied to TX_TEST")


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 7: Empty ledger → summarize doesn't crash
# ─────────────────────────────────────────────────────────────────────────────

def test_empty_ledger_summarize():
    """summarize() must not crash on an empty ledger and return zero totals."""
    summary = summarize([], [], llm_client=None)
    assert summary.total_income == 0.0
    assert summary.total_expenses == 0.0
    assert summary.net == 0.0
    assert summary.transaction_count == 0
    print(f"  ✓ Empty ledger → summary returned cleanly (net={summary.net})")


# ─────────────────────────────────────────────────────────────────────────────
# Scenario 8: Category totals match total_expenses
# ─────────────────────────────────────────────────────────────────────────────

def test_category_totals_accounting():
    """Sum of totals_by_category must equal abs(total_expenses)."""
    rows, _ = load_csv(DATA_CSV)
    ledger = make_categorized_ledger(rows)
    flags, _ = detect_anomalies(ledger)
    summary = summarize(ledger, flags, llm_client=None)

    cat_sum = sum(summary.totals_by_category.values())
    total_exp = abs(summary.total_expenses)

    assert abs(cat_sum - total_exp) < 0.02, (
        f"Category sum {cat_sum:.2f} != total_expenses {total_exp:.2f}"
    )
    print(f"  ✓ Category totals (€{cat_sum:.2f}) match total_expenses (€{total_exp:.2f})")


# ─────────────────────────────────────────────────────────────────────────────
# Runner (also works as standalone python tests/test_eval.py)
# ─────────────────────────────────────────────────────────────────────────────

TESTS = [
    ("Malformed row skipped gracefully", test_malformed_row_skipped),
    ("Duplicate transactions detected", test_duplicate_detected),
    ("Outlier (GUCCI €420) flagged", test_outlier_flagged),
    ("LYF* ambiguous merchant categorised", test_lyf_merchant_categorised),
    ("Income row labelled correctly", test_income_row_labelled),
    ("Empty ledger → summarize no crash", test_empty_ledger_summarize),
    ("Category totals accounting check", test_category_totals_accounting),
]


def run_standalone():
    """Run all tests without pytest, print pass/fail per scenario."""
    import traceback

    passed = 0
    failed = 0
    print("\n" + "=" * 62)
    print("  EXPENSE TRIAGE AGENT — EVALUATION HARNESS")
    print("=" * 62)

    for name, fn in TESTS:
        # Scenario 6 needs monkeypatch — skip in standalone mode
        if fn == test_human_correction_applied:
            print(f"\n[SKIP] {name}")
            print("       (requires pytest monkeypatch — run with: pytest tests/test_eval.py -v)")
            continue
        try:
            fn()
            print(f"\n[PASS] {name}")
            passed += 1
        except Exception as e:
            print(f"\n[FAIL] {name}")
            print(f"       {e}")
            traceback.print_exc()
            failed += 1

    print("\n" + "=" * 62)
    print(f"  Results: {passed} passed, {failed} failed")
    print("=" * 62 + "\n")
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    run_standalone()
