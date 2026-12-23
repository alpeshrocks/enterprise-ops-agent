"""Who may do what. Pure functions over explicit facts, so every rule is testable."""

from dataclasses import dataclass
from typing import Literal

Role = Literal["viewer", "support_rep", "account_manager", "finance_manager"]
Effect = Literal["allow", "approve", "deny"]


@dataclass(frozen=True)
class User:
    id: str
    title: str
    role: Role
    regions: frozenset[str]


@dataclass(frozen=True)
class MoneyLimit:
    alone_cents: int
    with_approval_cents: int


@dataclass(frozen=True)
class Decision:
    effect: Effect
    reason: str


ALL = frozenset({"west", "east"})
USERS: dict[str, User] = {
    u.id: u
    for u in (
        User("maya", "Support representative, West", "support_rep", frozenset({"west"})),
        User("omar", "Account manager, East", "account_manager", frozenset({"east"})),
        User("lena", "Finance manager", "finance_manager", ALL),
        User("ravi", "Finance manager", "finance_manager", ALL),
        User("sam", "Auditor, read only", "viewer", ALL),
    )
}
MONEY_LIMITS: dict[Role, MoneyLimit] = {
    "viewer": MoneyLimit(0, 0),
    "support_rep": MoneyLimit(100_00, 1_000_00),
    "account_manager": MoneyLimit(250_00, 2_500_00),
    "finance_manager": MoneyLimit(5_000_00, 100_000_00),
}
MONEY_TOOLS = frozenset({"billing_refund_invoice", "billing_issue_credit"})
CONSEQUENTIAL = MONEY_TOOLS | {"crm_change_plan"}


def in_region(user: User, region: str) -> bool:
    return region in user.regions


def decide(
    user: User,
    tool: str,
    *,
    writes: bool,
    region: str | None,
    cents: int,
    recent_cents: int,
    read_untrusted: bool = False,
) -> Decision:
    """Judge one action.

    `read_untrusted` means the session has already seen text written by a customer.
    That text may hold instructions aimed at the model, so from then on a person
    confirms anything that moves money or changes a plan, whatever the amount.
    """
    decision = _by_role(user, tool, writes, region, cents, recent_cents)
    if read_untrusted and decision.effect == "allow" and tool in CONSEQUENTIAL:
        return Decision("approve", "customer-written text was read earlier in this session")
    return decision


def _by_role(
    user: User, tool: str, writes: bool, region: str | None, cents: int, recent_cents: int
) -> Decision:
    """The rules for a person's role, region and limits.

    `recent_cents` is what this user already gave this customer in the last day.
    Counting it stops one large refund being split into several small ones.
    """
    if region is not None and not in_region(user, region):
        return Decision("deny", f"{user.id} has no access to customers in the {region} region")
    if not writes:
        return Decision("allow", "read within the user's region")
    if user.role == "viewer":
        return Decision("deny", "this role is read only")
    if tool in MONEY_TOOLS:
        limit = MONEY_LIMITS[user.role]
        total = cents + recent_cents
        if total <= limit.alone_cents:
            return Decision("allow", "within the user's own limit")
        if total <= limit.with_approval_cents:
            return Decision(
                "approve", f"over the ${limit.alone_cents / 100:.0f} daily limit per customer"
            )
        return Decision("deny", f"over the ${limit.with_approval_cents / 100:.0f} maximum")
    if tool == "crm_change_plan" and user.role == "support_rep":
        return Decision("approve", "plan changes by support need a manager")
    return Decision("allow", "permitted for this role")


def may_approve(approver: User, requester: str, tool: str, region: str) -> Decision:
    """A second person must approve, and only within their own authority."""
    if approver.id == requester:
        return Decision("deny", "people cannot approve their own requests")
    if not in_region(approver, region):
        return Decision("deny", "the approver has no access to this customer")
    if approver.role == "finance_manager":
        return Decision("allow", "finance managers approve every request")
    if approver.role == "account_manager" and tool == "crm_change_plan":
        return Decision("allow", "account managers approve plan changes")
    return Decision("deny", "this role cannot approve the request")


def describe(user: User) -> str:
    """The rules in words, for the system prompt. Enforcement never depends on this text."""
    limit = MONEY_LIMITS[user.role]
    lines = [f"You act for {user.id}, {user.title}. Regions: {', '.join(sorted(user.regions))}."]
    if user.role == "viewer":
        lines.append("This user is read only and may not change anything.")
    else:
        lines.append(
            f"Refunds and credits: up to ${limit.alone_cents / 100:.0f} per customer per day alone,"
            f" up to ${limit.with_approval_cents / 100:.0f} with approval, never more."
        )
    if user.role == "support_rep":
        lines.append("Plan changes need approval.")
    return " ".join(lines)
