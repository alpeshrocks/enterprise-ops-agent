"""Refuse actions built on facts the agent never looked up.

Small models often invent a plausible id or amount. Two checks catch that before
a tool runs: every id must have appeared in the request or a tool result, and an
invoice must have been read with a tool before it is refunded.
"""

import re
from collections.abc import Sequence

from opsagent.providers import Action, Message

_ID = re.compile(r"\b(?:C-[0-9]{3}|INV-[0-9]{4}|T-[0-9]{3})\b")
_HOW = {
    "C": "find the customer with crm_find_customer",
    "INV": "find it with billing_list_invoices",
    "T": "find it with support_list_tickets",
}


def objection(action: Action, messages: Sequence[Message]) -> str | None:
    """Explain what is ungrounded about the action, or return None when it is fine."""
    looked_up = " ".join(m.content for m in messages if m.role == "tool" and _is_result(m))
    given = " ".join(m.content for m in messages if m.role == "user")
    known = set(_ID.findall(looked_up)) | set(_ID.findall(given))
    for value in action.arguments.values():
        if isinstance(value, str) and _ID.fullmatch(value) and value not in known:
            hint = _HOW[value.split("-", 1)[0]]
            return f"{value} did not come from the user or a tool; {hint} first"
    if action.tool == "billing_refund_invoice":
        invoice = str(action.arguments.get("invoice_id", ""))
        if invoice not in _ID.findall(looked_up):
            return f"read {invoice} with billing_get_invoice first, to confirm the amount"
    return None


def _is_result(message: Message) -> bool:
    # Error texts echo back the id that was asked for, which must not make it known.
    return message.content.startswith("{")
