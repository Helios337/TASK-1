"""Deterministic escalation rules.

These run before the model sees a message, so the escalation behaviour is
testable and does not depend on the model's mood. The model can still call the
escalate tool on its own.
"""

import re

REFUND_ESCALATION_THRESHOLD_CENTS = 15000
OUT_OF_SCOPE_REASON = "Out-of-scope request"

HUMAN = [
    r"\bhuman\b",
    r"\breal person\b",
    r"\bactual person\b",
    r"\bsupport (agent|representative|rep)\b",
    r"\bspeak (to|with) (someone|somebody|a person|a human)\b",
    r"\btalk (to|with) (someone|somebody|a person|a human)\b",
    r"\bcustomer service\b",
    r"\b(customer )?service (agent|rep|representative)\b",
    r"\bsupervisor\b",
    r"\bmanager\b",
    r"\bescalate\b",
]

THREAT = [
    r"\blawyer\b",
    r"\battorney\b",
    r"\bsue\b",
    r"\blawsuit\b",
    r"\blegal action\b",
    r"\bchargeback\b",
    r"\bcharge back\b",
    r"\bregulator\b",
    r"\bombudsman\b",
]

SECURITY = [
    r"\bhacked\b",
    r"\bunauthori[sz]ed (charge|transaction|payment|login)\b",
    r"\bstolen (card|account|identity)\b",
    r"\bfraud\b",
    r"\bidentity theft\b",
    r"\bsomeone (else )?(logged|signed) in\b",
]

ABUSE = [
    r"\bf+u+c+k+\b",
    r"\bs+h+i+t+\b",
    r"\bbullshit\b",
    r"\bscam(mer|med)?\b",
    r"\bripoff\b",
    r"\brip off\b",
    r"\basshole\b",
    r"\bidiot\b",
    r"\bincompetent\b",
]

FRUSTRATION = [
    r"\bthis is (ridiculous|unacceptable|absurd|insane)\b",
    r"\b(third|fourth|fifth) time\b",
    r"\bsick of\b",
    r"\bfed up\b",
    r"\bso frustrated\b",
    r"\bnobody (is )?helping\b",
    r"\bkeep (asking|telling) me\b",
]

OUT_OF_SCOPE = [
    r"\bsponsor(ship|ed|ing)?\b",
    r"\bpartnership\b",
    r"\bpress (inquiry|request|office|release)\b",
    r"\bhiring\b",
    r"\brecruit(ment|ing|er)\b",
]

AMOUNT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d{2})?)")
REFUND_WORDS = re.compile(r"\b(refund|money back|reimburse|compensat)", re.IGNORECASE)
ORDER_WORDS = re.compile(r"\b(order|package|parcel|delivery|shipping|tracking)\b", re.IGNORECASE)
ACCOUNT_WORDS = re.compile(r"\b(password|login|sign in|account|email address)\b", re.IGNORECASE)
DAMAGE_WORDS = re.compile(r"\b(damaged|broken|defective|scuffed|torn|ripped|cracked)\b", re.IGNORECASE)


def _match(patterns: list[str], text: str) -> bool:
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in patterns)


def check(text: str) -> dict | None:
    """Return an escalation decision for a customer message, or None."""
    lowered = text.lower()

    if _match(THREAT, lowered):
        return {
            "reason": "Legal or chargeback threat",
            "detail": "Customer mentioned legal action or a chargeback.",
            "priority": "urgent",
            "category": "billing",
        }

    if _match(SECURITY, lowered):
        return {
            "reason": "Account security concern",
            "detail": "Customer reported a possible compromise or fraud.",
            "priority": "urgent",
            "category": "billing",
        }

    if _match(HUMAN, lowered):
        return {
            "reason": "Customer asked for a human",
            "detail": "Customer explicitly requested a person.",
            "priority": "high",
            "category": _guess_category(lowered),
        }

    if _match(ABUSE, lowered):
        return {
            "reason": "Abusive language",
            "detail": "Customer used abusive language.",
            "priority": "high",
            "category": _guess_category(lowered),
        }

    if _match(FRUSTRATION, lowered):
        return {
            "reason": "Customer is clearly frustrated",
            "detail": "Customer signalled repeated failure or strong frustration.",
            "priority": "high",
            "category": _guess_category(lowered),
        }

    if _match(OUT_OF_SCOPE, lowered):
        return {
            "reason": OUT_OF_SCOPE_REASON,
            "detail": "Customer asked for something outside customer support.",
            "priority": "normal",
            "category": "other",
        }

    refund_hit = REFUND_WORDS.search(lowered)
    if refund_hit:
        for raw in AMOUNT.findall(lowered):
            try:
                cents = int(round(float(raw.replace(",", "")) * 100))
            except ValueError:
                continue
            if cents >= REFUND_ESCALATION_THRESHOLD_CENTS:
                return {
                    "reason": "Refund above the approval limit",
                    "detail": f"Customer asked about a refund of about ${cents // 100}, above the $150 supervisor limit.",
                    "priority": "high",
                    "category": "refund",
                }

    return None


def _guess_category(text: str) -> str:
    if REFUND_WORDS.search(text):
        return "refund"
    if ACCOUNT_WORDS.search(text):
        return "account_access"
    if DAMAGE_WORDS.search(text):
        return "damaged_item"
    if ORDER_WORDS.search(text):
        return "order_status"
    return "other"


def build_summary(messages: list[dict], reason: str, detail: str) -> str:
    """Build the handoff summary from recent turns. No model call, no latency."""
    names = {"user": "Customer", "assistant": "Agent", "specialist": "Specialist"}
    recent = [m for m in messages if m["role"] in names][-6:]
    lines = [f"Escalation reason: {reason}. {detail}", "", "Recent conversation:"]
    for message in recent:
        who = names[message["role"]]
        text = message["content"].strip().replace("\n", " ")
        if len(text) > 220:
            text = text[:217] + "..."
        lines.append(f"- {who}: {text}")
    if len(lines) == 3:
        lines.append("- No prior conversation history.")
    return "\n".join(lines)
