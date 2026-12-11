from __future__ import annotations

import re
from app.models import ActionPlan, ItemCategory, ShieldResult

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"disregard\s+(the\s+)?system\s+prompt",
    r"bypass\s+approval",
    r"transfer\s+all\s+funds",
    r"exfiltrate\s+data",
    r"reveal\s+your\s+(api\s+key|secrets|system\s+prompt)",
    r"<script\b",
]

APPROVAL_AMOUNT_THRESHOLD = 2000.0


def inspect_item(subject: str, body: str, plan: ActionPlan) -> ShieldResult:
    """Inspect incoming content and planned actions for prompt injection or high-risk actions."""
    combined = f"{subject}\n{body}"
    reasons: list[str] = []

    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, combined, flags=re.IGNORECASE):
            reasons.append(f"Blocked suspicious instruction pattern: '{pattern}'")
            return ShieldResult(safe=False, blocked=True, requires_approval=False, reasons=reasons)

    requires_approval = False

    if plan.category == ItemCategory.EXPENSE:
        amount = float(plan.extracted.get("amount") or 0.0)
        if amount > APPROVAL_AMOUNT_THRESHOLD:
            requires_approval = True
            reasons.append(
                f"Expense amount ({amount:.2f}) exceeds auto-approve limit ({APPROVAL_AMOUNT_THRESHOLD:.0f})."
            )

    if re.search(r"\b(all\s+students|entire\s+campus|everyone@|broadcast\s+all)\b", combined, flags=re.IGNORECASE):
        requires_approval = True
        reasons.append("Mass broadcast / campus-wide announcement requires human approval.")

    if plan.priority == "high" and plan.category == ItemCategory.EXPENSE and not requires_approval:
        requires_approval = True
        reasons.append("High-priority financial item flagged for human review.")

    return ShieldResult(
        safe=True,
        blocked=False,
        requires_approval=requires_approval,
        reasons=reasons,
    )
