#!/usr/bin/env python3
"""
Expense Triage Agent — CLI entry point.

Usage:
    python main.py
    python main.py --instruction "Flag duplicates and show me a summary"
    python main.py --csv path/to/other.csv
    python main.py --non-interactive   # skips human checkpoint (useful for CI)
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from agent.agent import run_agent


def main():
    parser = argparse.ArgumentParser(
        description="Expense Triage Agent — categorize, flag anomalies, and summarize transactions."
    )
    parser.add_argument(
        "--instruction",
        default="Categorize everything and flag anything unusual this month.",
        help="Natural-language instruction for the agent.",
    )
    parser.add_argument(
        "--csv",
        default=None,
        help="Path to transactions CSV (default: data/transactions.csv).",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Skip human-in-the-loop checkpoint (for automated runs).",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="Anthropic API key (overrides ANTHROPIC_API_KEY env var).",
    )
    args = parser.parse_args()

    run_agent(
        instruction=args.instruction,
        csv_path=Path(args.csv) if args.csv else None,
        non_interactive=args.non_interactive,
        api_key=args.api_key,
    )


if __name__ == "__main__":
    main()
