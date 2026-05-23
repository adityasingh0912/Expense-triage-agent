"""
Planner — interprets the user's natural-language instruction and produces
an explicit, ordered list of sub-tasks for the agent to execute.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field


AVAILABLE_TOOLS = ["categorize", "detect_anomalies", "summarize"]
ANOMALY_TYPES   = ["duplicate", "outlier", "new_merchant", "spend_spike"]

SYSTEM_PROMPT = """You are the planning module for an Expense Triage Agent.

Your job is to read a user instruction and a description of the CSV that has been loaded,
then produce an explicit, ordered execution plan.

Available tools:
- categorize       : label each transaction with a category and confidence score
- detect_anomalies : surface duplicates, outliers, new merchants, spend spikes
- summarize        : produce totals-by-category, anomaly report, and month narrative

Anomaly types available: duplicate, outlier, new_merchant, spend_spike

Rules:
1. Always include "categorize" — it must run before the others.
2. Include "detect_anomalies" if the user mentions anything about unusual, flagging, anomalies, duplicates, or review.
3. Include "summarize" if the user wants a report, summary, totals, or overview.
4. If the user asks to flag ONLY specific anomaly types (e.g. "only duplicates"), set anomaly_filter to just those types.
   If the user wants all anomalies or doesn't specify, set anomaly_filter to ["duplicate","outlier","new_merchant","spend_spike"].
5. Return ONLY a JSON object — no markdown, no prose outside the JSON.

JSON schema:
{
  "understanding": "<one sentence: what the user wants>",
  "steps": [
    {
      "step": 1,
      "tool": "<tool name>",
      "reason": "<one sentence: why this tool at this point>"
    }
  ],
  "anomaly_filter": ["<one or more of: duplicate, outlier, new_merchant, spend_spike>"],
  "human_checkpoint_after": <step number where human review of low-confidence items happens>,
  "notes": "<any special instructions or edge cases to watch for>"
}"""


@dataclass
class ExecutionPlan:
    understanding: str
    steps: list[dict]
    human_checkpoint_after: int
    notes: str
    anomaly_filter: list[str] = field(default_factory=lambda: list(ANOMALY_TYPES))

    def tool_sequence(self) -> list[str]:
        return [s["tool"] for s in self.steps]


def plan(instruction: str, csv_summary: str, llm_client) -> ExecutionPlan:
    user_msg = f"""User instruction: "{instruction}"

CSV loaded: {csv_summary}

Produce the execution plan."""

    try:
        response = llm_client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            max_completion_tokens=600,
            temperature=0.2,
            stream=False,
        )
        raw = response.choices[0].message.content.strip()
        raw = re.sub(r"^```json\s*|```$", "", raw, flags=re.MULTILINE).strip()
        data = json.loads(raw)

        # Validate anomaly_filter values — ignore unknown types
        raw_filter = data.get("anomaly_filter", ANOMALY_TYPES)
        anomaly_filter = [t for t in raw_filter if t in ANOMALY_TYPES] or list(ANOMALY_TYPES)

        return ExecutionPlan(
            understanding=data.get("understanding", ""),
            steps=data.get("steps", []),
            human_checkpoint_after=data.get("human_checkpoint_after", 1),
            notes=data.get("notes", ""),
            anomaly_filter=anomaly_filter,
        )
    except Exception as e:
        return ExecutionPlan(
            understanding="(planner error — running full default plan)",
            steps=[
                {"step": 1, "tool": "categorize",       "reason": "Label every transaction."},
                {"step": 2, "tool": "detect_anomalies", "reason": "Find unusual activity."},
                {"step": 3, "tool": "summarize",        "reason": "Produce month summary."},
            ],
            human_checkpoint_after=1,
            notes=f"Planner fallback triggered: {e}",
            anomaly_filter=list(ANOMALY_TYPES),
        )
