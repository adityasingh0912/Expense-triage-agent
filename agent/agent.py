"""
Expense Triage Agent — main orchestration loop.

Flow:
  1. Load & validate CSV
  2. Planner: decompose instruction into steps
  3. Execute: categorize → [human checkpoint] → detect_anomalies → summarize
  4. Print final report

Human-in-the-loop:
  After categorization, any transaction with confidence < LOW_CONF_THRESHOLD
  is shown to the user for confirmation or correction before proceeding.
"""

from __future__ import annotations

import csv
import os
import sys
from pathlib import Path
from typing import Optional

from groq import Groq
from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich import box
from rich.prompt import Prompt, Confirm

# ── Local imports ────────────────────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent.parent))
from agent.planner import plan, ExecutionPlan
from tools.categorizer import categorize, CATEGORIES
from tools.anomaly_detector import detect_anomalies
from tools.summarizer import summarize

load_dotenv()

console = Console()

LOW_CONF_THRESHOLD = 0.70   # below this → human review
DEFAULT_CSV = Path(__file__).parent.parent / "data" / "transactions.csv"


# ─────────────────────────────────────────────────────────────────────────────
# CSV loading
# ─────────────────────────────────────────────────────────────────────────────

def load_csv(path: Path) -> tuple[list[dict], list[dict]]:
    """
    Load transactions from CSV.
    Returns (clean_rows, malformed_rows).
    A row is malformed if 'amount' cannot be cast to float.
    """
    clean, malformed = [], []
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for i, row in enumerate(reader, 1):
            raw_amount = row.get("amount", "").strip()
            try:
                row["amount"] = float(raw_amount)
                clean.append(dict(row))
            except ValueError:
                row["_row_number"] = i
                row["_bad_amount"] = raw_amount
                malformed.append(dict(row))
    return clean, malformed


def csv_summary(rows: list[dict], malformed: list[dict]) -> str:
    dates = [r["date"] for r in rows if r.get("date")]
    return (
        f"{len(rows)} valid rows + {len(malformed)} malformed; "
        f"columns: transaction_id, date, merchant, description, amount, currency, account; "
        f"date range: {min(dates) if dates else '?'} to {max(dates) if dates else '?'}"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Human-in-the-loop checkpoint
# ─────────────────────────────────────────────────────────────────────────────

def human_checkpoint(
    low_conf_results: list,   # list[CategorizationResult]
    ledger: list[dict],
) -> list[dict]:
    """
    Show low-confidence categorisations to the user.
    Accepted corrections flow back into the ledger.
    Returns the (possibly updated) ledger.
    """
    if not low_conf_results:
        console.print("[green]✓ No low-confidence categorisations — checkpoint passed automatically.[/green]\n")
        return ledger

    console.print(Panel(
        f"[bold yellow]⚠  HUMAN REVIEW REQUIRED[/bold yellow]\n\n"
        f"{len(low_conf_results)} transaction(s) were categorised with low confidence.\n"
        f"Please confirm or correct each one.",
        title="Human-in-the-Loop Checkpoint",
        border_style="yellow",
    ))

    table = Table(box=box.ROUNDED, show_header=True, header_style="bold cyan")
    table.add_column("#", style="dim", width=4)
    table.add_column("TX ID", width=8)
    table.add_column("Merchant", width=22)
    table.add_column("Amount", justify="right", width=10)
    table.add_column("Suggested", width=22)
    table.add_column("Confidence", justify="right", width=11)

    for i, r in enumerate(low_conf_results, 1):
        row_data = next((row for row in ledger if row["transaction_id"] == r.transaction_id), {})
        amount = row_data.get("amount", "?")
        table.add_row(
            str(i),
            r.transaction_id,
            r.merchant[:22],
            f"€{abs(float(amount)):.2f}" if isinstance(amount, (int, float)) else str(amount),
            r.category,
            f"{r.confidence:.0%}",
        )
    console.print(table)

    console.print(f"\n[dim]Available categories: {', '.join(CATEGORIES)}[/dim]\n")

    corrections: dict[str, str] = {}
    for i, r in enumerate(low_conf_results, 1):
        console.print(f"[bold]#{i}[/bold] [cyan]{r.transaction_id}[/cyan] — {r.merchant}")
        if r.llm_reasoning:
            console.print(f"   [dim]LLM reasoning: {r.llm_reasoning}[/dim]")

        user_input = Prompt.ask(
            f"   Category? [dim](press Enter to accept '[green]{r.category}[/green]', or type correction)[/dim]",
            default="",
        )
        if user_input.strip():
            new_cat = user_input.strip().lower().replace(" ", "_")
            if new_cat in CATEGORIES:
                corrections[r.transaction_id] = new_cat
                console.print(f"   [green]✓ Corrected to '{new_cat}'[/green]")
            else:
                console.print(f"   [yellow]Unknown category '{new_cat}' — keeping '{r.category}'[/yellow]")
        console.print()

    # Apply corrections to ledger
    if corrections:
        for row in ledger:
            if row["transaction_id"] in corrections:
                row["category"] = corrections[row["transaction_id"]]
                row["_human_corrected"] = True
        console.print(f"[green]✓ {len(corrections)} correction(s) applied to ledger.[/green]\n")
    else:
        console.print("[green]✓ All suggestions accepted.[/green]\n")

    return ledger


# ─────────────────────────────────────────────────────────────────────────────
# Reporting
# ─────────────────────────────────────────────────────────────────────────────

def print_report(summary, malformed_rows: list[dict]) -> None:
    """Pretty-print the final monthly report."""
    console.print()
    console.print(Panel(
        "[bold white]EXPENSE TRIAGE REPORT[/bold white]",
        subtitle=f"{summary.date_range.get('from')} → {summary.date_range.get('to')}",
        style="bold blue",
    ))

    # ── Financial overview ──────────────────────────────────────────────────
    net_color = "green" if summary.net >= 0 else "red"
    console.print(f"\n[bold]Financial Overview[/bold]")
    console.print(f"  Income:    [green]€{summary.total_income:>10.2f}[/green]")
    console.print(f"  Expenses:  [red]€{abs(summary.total_expenses):>10.2f}[/red]")
    console.print(f"  Net:       [{net_color}]€{summary.net:>10.2f}[/{net_color}]")
    console.print(f"  Accounts:  {', '.join(summary.accounts)}")
    console.print(f"  Transactions processed: {summary.transaction_count}")
    if summary.malformed_count:
        console.print(f"  [yellow]Malformed rows skipped: {summary.malformed_count}[/yellow]")

    # ── Category totals ─────────────────────────────────────────────────────
    console.print(f"\n[bold]Spending by Category[/bold]")
    cat_table = Table(box=box.SIMPLE, show_header=True, header_style="bold")
    cat_table.add_column("Category", style="cyan")
    cat_table.add_column("Total (EUR)", justify="right")
    cat_table.add_column("% of Expenses", justify="right")
    total_exp = abs(summary.total_expenses) or 1
    for cat, amt in summary.totals_by_category.items():
        pct = amt / total_exp * 100
        cat_table.add_row(cat, f"€{amt:.2f}", f"{pct:.1f}%")
    console.print(cat_table)

    # ── Anomalies ───────────────────────────────────────────────────────────
    if summary.anomaly_report:
        console.print(f"\n[bold]Anomalies Detected ({len(summary.anomaly_report)})[/bold]")
        for flag in summary.anomaly_report:
            sev_color = {"high": "red", "medium": "yellow", "low": "dim"}.get(flag["severity"], "white")
            amt_str = f"€{abs(flag['amount']):.2f}" if flag["amount"] else ""
            console.print(
                f"  [{sev_color}][{flag['type'].upper()}][/{sev_color}] "
                f"[cyan]{flag['transaction_id']}[/cyan] {flag['merchant']} {amt_str}\n"
                f"    [dim]{flag['reason']}[/dim]"
            )
    else:
        console.print("\n[green]No anomalies detected.[/green]")

    # ── Malformed rows ──────────────────────────────────────────────────────
    if malformed_rows:
        console.print(f"\n[bold yellow]Skipped / Malformed Rows[/bold yellow]")
        for row in malformed_rows:
            console.print(
                f"  [yellow]Row {row.get('_row_number', '?')}:[/yellow] "
                f"{row.get('transaction_id', '?')} — "
                f"bad amount value: '{row.get('_bad_amount', '?')}'"
            )

    # ── Narrative ───────────────────────────────────────────────────────────
    console.print(f"\n[bold]Month Narrative[/bold]")
    console.print(Panel(summary.narrative, border_style="dim"))
    console.print()


# ─────────────────────────────────────────────────────────────────────────────
# Main agent
# ─────────────────────────────────────────────────────────────────────────────

def run_agent(
    instruction: str = "Categorize everything and flag anything unusual this month.",
    csv_path: Optional[Path] = None,
    non_interactive: bool = False,
    api_key: Optional[str] = None,
) -> dict:
    """
    Run the full Expense Triage Agent.

    Parameters
    ----------
    instruction      : natural-language task instruction
    csv_path         : path to transactions CSV (defaults to data/transactions.csv)
    non_interactive  : skip human checkpoint (used in eval harness)
    api_key          : Anthropic API key (falls back to ANTHROPIC_API_KEY env var)

    Returns
    -------
    dict with keys: ledger, anomalies, summary, malformed_rows, plan
    """
    csv_path = csv_path or DEFAULT_CSV

    # ── Init LLM client ──────────────────────────────────────────────────────
    key = api_key or os.environ.get("GROQ_API_KEY")
    if not key:
        console.print("[red]Error: GROQ_API_KEY not set. Add it to .env or pass --api-key.[/red]")
        sys.exit(1)
    client = Groq(api_key=key)

    console.print(Panel(
        f"[bold]Expense Triage Agent[/bold]\n[dim]{instruction}[/dim]",
        border_style="blue",
    ))

    # ── Step 0: Load CSV ─────────────────────────────────────────────────────
    console.print("[bold blue]► Loading CSV…[/bold blue]")
    rows, malformed = load_csv(csv_path)
    summary_str = csv_summary(rows, malformed)
    console.print(f"  {summary_str}")
    if malformed:
        console.print(f"  [yellow]⚠  {len(malformed)} malformed row(s) will be skipped.[/yellow]")
    console.print()

    # ── Step 1: Plan ─────────────────────────────────────────────────────────
    console.print("[bold blue]► Planning…[/bold blue]")
    exec_plan = plan(instruction, summary_str, client)
    console.print(f"  [dim]Understanding:[/dim] {exec_plan.understanding}")
    for step in exec_plan.steps:
        console.print(f"  [dim]Step {step['step']}:[/dim] [cyan]{step['tool']}[/cyan] — {step['reason']}")
    if exec_plan.notes:
        console.print(f"  [dim]Notes: {exec_plan.notes}[/dim]")
    console.print()

    # ── Step 2: Categorize ───────────────────────────────────────────────────
    console.print("[bold blue]► Categorizing transactions…[/bold blue]")
    cat_results = []
    ledger = []
    low_conf = []

    for row in rows:
        result = categorize(row, llm_client=client)
        cat_results.append(result)
        enriched = {
            **row,
            "category": result.category,
            "_confidence": result.confidence,
            "_cat_method": result.method,
        }
        ledger.append(enriched)
        if result.confidence < LOW_CONF_THRESHOLD:
            low_conf.append(result)

    rule_count = sum(1 for r in cat_results if r.method == "rule")
    llm_count = sum(1 for r in cat_results if r.method.startswith("llm"))
    console.print(
        f"  Categorized {len(cat_results)} transactions "
        f"({rule_count} via rules, {llm_count} via LLM, "
        f"{len(low_conf)} low-confidence)."
    )
    console.print()

    # ── Human checkpoint ─────────────────────────────────────────────────────
    if not non_interactive:
        ledger = human_checkpoint(low_conf, ledger)
    else:
        # In non-interactive mode, keep suggested categories as-is
        console.print("[dim](Non-interactive mode: human checkpoint skipped)[/dim]\n")

    # ── Step 3: Detect anomalies ─────────────────────────────────────────────
    console.print("[bold blue]► Detecting anomalies…[/bold blue]")
    anomalies, skipped = detect_anomalies(ledger)

    # Apply planner filter — only keep anomaly types the instruction asked for
    active_filter = exec_plan.anomaly_filter
    filtered_anomalies = [
        f for f in anomalies
        if f.anomaly_type in active_filter or f.anomaly_type == "malformed"
    ]
    if set(active_filter) != {"duplicate", "outlier", "new_merchant", "spend_spike"}:
        console.print(f"  [dim]Filter active: showing only {', '.join(active_filter)}[/dim]")

    by_type: dict[str, int] = {}
    for f in filtered_anomalies:
        by_type[f.anomaly_type] = by_type.get(f.anomaly_type, 0) + 1
    type_str = ", ".join(f"{v} {k}" for k, v in by_type.items())
    console.print(f"  Flagged {len(filtered_anomalies)} anomalies: {type_str or 'none'}.")
    console.print()

    anomalies = filtered_anomalies

    # ── Step 4: Summarize ─────────────────────────────────────────────────────
    console.print("[bold blue]► Summarizing…[/bold blue]")
    month_summary = summarize(ledger, anomalies, llm_client=client)
    console.print()

    # ── Final report ──────────────────────────────────────────────────────────
    print_report(month_summary, malformed)

    return {
        "ledger": ledger,
        "anomalies": anomalies,
        "summary": month_summary,
        "malformed_rows": malformed,
        "plan": exec_plan,
    }
