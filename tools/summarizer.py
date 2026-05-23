"""
Tool 3: summarize(ledger, anomalies) → structured monthly summary
"""

from __future__ import annotations
from dataclasses import dataclass, asdict
import pandas as pd


@dataclass
class MonthlySummary:
    date_range: dict
    total_income: float
    total_expenses: float
    net: float
    totals_by_category: dict
    anomaly_report: list
    narrative: str
    transaction_count: int
    malformed_count: int
    accounts: list

    def to_dict(self):
        return asdict(self)


def summarize(ledger: list[dict], anomalies: list, llm_client=None) -> MonthlySummary:
    if not ledger:
        return MonthlySummary({}, 0.0, 0.0, 0.0, {}, [], "No transactions to summarise.", 0, 0, [])

    df = pd.DataFrame(ledger)
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    df = df.dropna(subset=["amount"])

    income_df  = df[df["amount"] > 0]
    expense_df = df[df["amount"] < 0]

    total_income   = round(income_df["amount"].sum(), 2)
    total_expenses = round(expense_df["amount"].sum(), 2)
    net            = round(total_income + total_expenses, 2)

    cat_totals = (
        expense_df.groupby("category")["amount"]
        .sum().abs().sort_values(ascending=False)
    )
    totals_by_category = {c: round(a, 2) for c, a in cat_totals.items()}

    dates = pd.to_datetime(df["date"], errors="coerce").dropna()
    date_range = {
        "from": str(dates.min().date()) if len(dates) else "",
        "to":   str(dates.max().date()) if len(dates) else "",
    }
    accounts = sorted(df["account"].dropna().unique().tolist()) if "account" in df.columns else []

    anomaly_report = [
        {
            "transaction_id": f.transaction_id,
            "merchant":       f.merchant,
            "amount":         f.amount,
            "date":           f.date,
            "category":       f.category,
            "type":           f.anomaly_type,
            "severity":       f.severity,
            "reason":         f.reason,
        }
        for f in anomalies
    ]
    malformed_count = sum(1 for f in anomalies if f.anomaly_type == "malformed")

    narrative = _generate_narrative(
        date_range, total_income, total_expenses, net,
        totals_by_category, anomaly_report, llm_client,
    )

    return MonthlySummary(
        date_range=date_range,
        total_income=total_income,
        total_expenses=total_expenses,
        net=net,
        totals_by_category=totals_by_category,
        anomaly_report=anomaly_report,
        narrative=narrative,
        transaction_count=len(df),
        malformed_count=malformed_count,
        accounts=accounts,
    )


def _generate_narrative(date_range, total_income, total_expenses, net,
                         totals_by_category, anomaly_report, client) -> str:
    if client is None:
        top = list(totals_by_category.items())[:3]
        cat_str  = ", ".join(f"{c} (€{a:.0f})" for c, a in top)
        net_word = "surplus" if net >= 0 else "deficit"
        return (
            f"Income €{total_income:.2f}, expenses €{abs(total_expenses):.2f}, "
            f"net {net_word} €{abs(net):.2f}. "
            f"Top categories: {cat_str}. "
            f"{len(anomaly_report)} anomaly/anomalies flagged."
        )

    cat_lines     = "\n".join(f"  {c}: €{a:.2f}" for c, a in list(totals_by_category.items())[:8])
    anomaly_lines = "\n".join(
        f"  [{f['type'].upper()}] {f['merchant']} — {f['reason']}"
        for f in anomaly_report[:6]
    )

    prompt = f"""Write a concise 3-5 sentence plain-English narrative summary of this month's spending.
Be specific, mention notable patterns, flag concerns. No bullet points — flowing prose only.

Period: {date_range.get('from')} to {date_range.get('to')}
Income: €{total_income:.2f}
Total expenses: €{abs(total_expenses):.2f}
Net: €{net:.2f} ({'surplus' if net >= 0 else 'deficit'})

Spending by category:
{cat_lines}

Anomalies:
{anomaly_lines or "  None"}"""

    try:
        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": prompt}],
            max_completion_tokens=300,
            temperature=0.3,
            stream=False,
        )
        return response.choices[0].message.content.strip()
    except Exception as e:
        return f"[Narrative generation failed: {e}]"
