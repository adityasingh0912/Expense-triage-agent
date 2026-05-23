"""
Tool 2: detect_anomalies(ledger) → list of flagged rows with reasons

Detects:
  - Duplicate charges (same merchant + date + amount)
  - Statistical outliers (IQR method per category)
  - New/first-seen merchants (store numbers stripped before check)
  - Spend spikes (single tx > 3× category mean, min €80)

Failure modes handled:
  - Malformed / missing rows → skipped with a report entry
  - Empty ledger → returns empty list, no crash
  - Single-row categories → skipped for IQR (not enough data)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
import pandas as pd
import numpy as np


@dataclass
class AnomalyFlag:
    transaction_id: str
    merchant: str
    amount: float
    date: str
    category: str
    anomaly_type: str   # "duplicate" | "outlier" | "new_merchant" | "spend_spike" | "malformed"
    reason: str
    severity: str       # "low" | "medium" | "high"


# Strip trailing store numbers / branch codes before merchant comparison
# e.g. "ALBERT HEIJN 1023" → "ALBERT HEIJN", "STARBUCKS #4291" → "STARBUCKS"
_STORE_NUMBER_RE = re.compile(r"[\s#\-]+\d{2,}$")

def _normalize_merchant(name: str) -> str:
    return _STORE_NUMBER_RE.sub("", name.strip().upper()).strip()


def detect_anomalies(ledger: list[dict]) -> tuple[list[AnomalyFlag], list[dict]]:
    """
    Analyse a categorised ledger for anomalies.

    Parameters
    ----------
    ledger : list[dict]
        Each dict must have: transaction_id, date, merchant, amount, category.
        Rows with unparseable/missing data are skipped gracefully.

    Returns
    -------
    (flags, skipped_rows)
    """
    flags: list[AnomalyFlag] = []
    skipped: list[dict] = []
    clean_rows: list[dict] = []

    # ── 1. Validate & clean rows ─────────────────────────────────────────────
    for row in ledger:
        try:
            amt = float(row["amount"])
            _ = str(row["transaction_id"])
            _ = str(row["merchant"])
            _ = str(row["date"])
            clean_rows.append({**row, "amount": amt})
        except (KeyError, TypeError, ValueError) as e:
            skipped.append({**row, "_skip_reason": str(e)})

    if not clean_rows:
        return [], skipped

    df = pd.DataFrame(clean_rows)
    expense_df = df[df["amount"] < 0].copy()

    # ── 2. Duplicates ────────────────────────────────────────────────────────
    dup_mask = expense_df.duplicated(subset=["date", "merchant", "amount"], keep=False)
    for _, row in expense_df[dup_mask].iterrows():
        severity = "high" if abs(row["amount"]) > 50 else "medium"
        flags.append(AnomalyFlag(
            transaction_id=row["transaction_id"],
            merchant=row["merchant"],
            amount=row["amount"],
            date=row["date"],
            category=row.get("category", "unknown"),
            anomaly_type="duplicate",
            reason=(
                f"Exact duplicate charge — same merchant, date, and amount "
                f"(€{abs(row['amount']):.2f}) appear {dup_mask.sum()} times."
            ),
            severity=severity,
        ))

    # ── 3. Per-category outliers (IQR) ───────────────────────────────────────
    for cat, group in expense_df.groupby("category"):
        amounts = group["amount"].abs()
        if len(amounts) < 4:
            continue

        q1, q3 = amounts.quantile(0.25), amounts.quantile(0.75)
        iqr = q3 - q1
        upper_fence = q3 + 1.5 * iqr

        for _, row in group[amounts > upper_fence].iterrows():
            flags.append(AnomalyFlag(
                transaction_id=row["transaction_id"],
                merchant=row["merchant"],
                amount=row["amount"],
                date=row["date"],
                category=cat,
                anomaly_type="outlier",
                reason=(
                    f"Amount €{abs(row['amount']):.2f} exceeds the IQR upper fence "
                    f"of €{upper_fence:.2f} for category '{cat}' "
                    f"(median €{amounts.median():.2f})."
                ),
                severity="high" if abs(row["amount"]) > upper_fence * 1.5 else "medium",
            ))

    # ── 4. Spend spikes (> 3× category mean AND > €80 absolute) ─────────────
    SPIKE_MULTIPLIER = 3.0
    SPIKE_MIN_AMOUNT = 80.0

    cat_means = expense_df.groupby("category")["amount"].apply(lambda s: s.abs().mean())
    outlier_ids = {f.transaction_id for f in flags if f.anomaly_type == "outlier"}

    for _, row in expense_df.iterrows():
        if row["transaction_id"] in outlier_ids:
            continue  # already flagged as IQR outlier
        cat = row.get("category", "unknown")
        mean = cat_means.get(cat, 0)
        amt = abs(row["amount"])
        if mean > 0 and amt > SPIKE_MULTIPLIER * mean and amt > SPIKE_MIN_AMOUNT:
            flags.append(AnomalyFlag(
                transaction_id=row["transaction_id"],
                merchant=row["merchant"],
                amount=row["amount"],
                date=row["date"],
                category=cat,
                anomaly_type="spend_spike",
                reason=(
                    f"Single transaction (€{amt:.2f}) is "
                    f"{amt / mean:.1f}× the category mean "
                    f"(€{mean:.2f}) for '{cat}'."
                ),
                severity="medium",
            ))

    # ── 5. New merchants — normalized (store numbers stripped) ───────────────
    # Known chain names are whitelisted — a single visit to a familiar
    # supermarket / transport provider is not suspicious.
    KNOWN_CHAINS = {
        "ALBERT HEIJN", "JUMBO", "LIDL", "MARQT", "AH",
        "NS REIZIGERS", "GVB", "UBER", "SHELL TANKSTATION",
        "STARBUCKS", "NETFLIX", "SPOTIFY", "KPN", "T-MOBILE",
        "VATTENFALL ENERGY", "WATERNET", "ETOS", "KRUIDVAT",
    }
    expense_df = expense_df.copy()
    expense_df["_merchant_norm"] = expense_df["merchant"].apply(_normalize_merchant)

    norm_counts = expense_df["_merchant_norm"].value_counts()
    first_time_norms = set(norm_counts[norm_counts == 1].index)

    flagged_tx_ids = {f.transaction_id for f in flags}

    for _, row in expense_df[expense_df["_merchant_norm"].isin(first_time_norms)].iterrows():
        if row["_merchant_norm"] in KNOWN_CHAINS:
            continue  # recognised chain — single visit is not suspicious
        if abs(row["amount"]) > 30 and row["transaction_id"] not in flagged_tx_ids:
            flags.append(AnomalyFlag(
                transaction_id=row["transaction_id"],
                merchant=row["merchant"],
                amount=row["amount"],
                date=row["date"],
                category=row.get("category", "unknown"),
                anomaly_type="new_merchant",
                reason=(
                    f"'{row['merchant']}' appears only once this month "
                    f"(€{abs(row['amount']):.2f}). May warrant review."
                ),
                severity="low",
            ))

    # ── 6. Malformed rows ────────────────────────────────────────────────────
    for row in skipped:
        flags.append(AnomalyFlag(
            transaction_id=row.get("transaction_id", "UNKNOWN"),
            merchant=row.get("merchant", "UNKNOWN"),
            amount=0.0,
            date=row.get("date", ""),
            category="malformed",
            anomaly_type="malformed",
            reason=f"Row skipped: {row.get('_skip_reason', 'unparseable data')}",
            severity="low",
        ))

    return flags, skipped
