"""
Tool 1: categorize(transaction) → category label + confidence score

Rule/lookup layer first; falls back to Groq LLM for ambiguous cases.
"""

from __future__ import annotations
import re
from dataclasses import dataclass
from typing import Optional

CATEGORIES = [
    "groceries", "transport", "utilities", "dining", "entertainment",
    "health_pharmacy", "shopping_electronics", "shopping_clothing",
    "shopping_general", "subscriptions", "income", "uncategorized",
]

MERCHANT_RULES: list[tuple[re.Pattern, str, float]] = [
    (re.compile(r"ALBERT HEIJN|JUMBO|LIDL|MARQT|AH "),          "groceries",             0.97),
    (re.compile(r"NS REIZIGERS|GVB|OV-CHIPKAART|UBER"),            "transport",             0.96),
    (re.compile(r"LYF\*"),                                               "transport",             0.68),
    (re.compile(r"SHELL|ESSO|BP |TOTAL ENERGIE"),                "transport",             0.93),
    (re.compile(r"KPN|T-MOBILE|VODAFONE|VATTENFALL|WATERNET"),   "utilities",             0.97),
    (re.compile(r"SNACKBAR|RESTAURANT|CAFE|PIZZA|STARBUCKS|DOMINOS"), "dining",           0.95),
    (re.compile(r"PATHE|CINEMA|THEATER|BIOSCOOP"),               "entertainment",         0.97),
    (re.compile(r"NETFLIX|SPOTIFY|DISNEY\+|HBO|APPLE\.COM/BILL"),"subscriptions",         0.97),
    (re.compile(r"ETOS|KRUIDVAT|APOTHEEK|PHARMACY|DA DROGIST"),  "health_pharmacy",       0.95),
    (re.compile(r"MEDIAMARKT|COOLBLUE|APPLE STORE"),             "shopping_electronics",  0.95),
    (re.compile(r"GUCCI|ZARA|H&M|PRIMARK|UNIQLO|C&A"),          "shopping_clothing",     0.95),
    (re.compile(r"BOL\.COM|HEMA|ACTION|IKEA|AMAZON"),            "shopping_general",      0.95),
    (re.compile(r"PAYROLL|SALARY|LOON|SALARIS"),                 "income",                0.99),
]


@dataclass
class CategorizationResult:
    transaction_id: str
    merchant: str
    category: str
    confidence: float
    method: str
    llm_reasoning: Optional[str] = None


def categorize(transaction: dict, llm_client=None) -> CategorizationResult:
    tx_id    = transaction.get("transaction_id", "UNKNOWN")
    merchant = str(transaction.get("merchant", "")).strip().upper()
    description = str(transaction.get("description", "")).strip()
    amount   = transaction.get("amount", 0)

    if not merchant:
        return CategorizationResult(tx_id, merchant, "uncategorized", 0.0, "rule")

    for pattern, category, confidence in MERCHANT_RULES:
        if pattern.search(merchant):
            return CategorizationResult(tx_id, merchant, category, confidence, "rule")

    if llm_client is not None:
        return _llm_categorize(tx_id, merchant, description, amount, llm_client)

    return CategorizationResult(tx_id, merchant, "uncategorized", 0.30, "rule")


def _llm_categorize(tx_id, merchant, description, amount, client) -> CategorizationResult:
    import json

    prompt = f"""Categorize this bank transaction into exactly one of these categories:
{", ".join(CATEGORIES)}

Transaction:
- Merchant: {merchant}
- Description: {description or "(none)"}
- Amount: {amount} EUR

Respond with a JSON object only — no markdown, no explanation outside the JSON:
{{"category": "<category>", "confidence": <0.0-1.0>, "reasoning": "<one sentence>"}}"""

    try:
        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": prompt}],
            max_completion_tokens=200,
            temperature=0.1,
            stream=False,
        )
        raw = response.choices[0].message.content.strip()
        raw = re.sub(r"^```json\s*|```$", "", raw, flags=re.MULTILINE).strip()
        data = json.loads(raw)
        category = data.get("category", "uncategorized")
        if category not in CATEGORIES:
            category = "uncategorized"
        return CategorizationResult(
            tx_id, merchant, category,
            float(data.get("confidence", 0.5)),
            "llm",
            data.get("reasoning"),
        )
    except Exception as e:
        return CategorizationResult(tx_id, merchant, "uncategorized", 0.25, "llm_fallback", f"LLM error: {e}")
