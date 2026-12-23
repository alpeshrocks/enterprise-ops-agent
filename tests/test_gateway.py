import pytest

from opsagent import audit
from opsagent.gateway import ApprovalError, Gateway
from opsagent.store import Store


def refund(gateway: Gateway, user: str, invoice: str, amount: object, key: str):
    args = {"invoice_id": invoice, "amount": amount, "reason": "duplicate charge"}
    return gateway.call(user, "billing_refund_invoice", args, key)


def paid_back(store: Store, invoice: str) -> int:
    row = store.one("SELECT refunded_cents FROM invoices WHERE id = ?", (invoice,))
    assert row
    return row["refunded_cents"]


def test_small_refund_runs_and_large_one_waits(gateway: Gateway, store: Store) -> None:
    assert refund(gateway, "maya", "INV-2004", 49, "k1").status == "ok"
    assert paid_back(store, "INV-2004") == 4900
    outcome = refund(gateway, "maya", "INV-2002", 499, "k2")
    assert outcome.status == "needs_approval"
    assert paid_back(store, "INV-2002") == 0


def test_approval_runs_the_stored_action_once(gateway: Gateway, store: Store) -> None:
    asked = refund(gateway, "maya", "INV-2002", 499, "k1")
    assert asked.approval_id
    assert gateway.resolve(asked.approval_id, "lena", approve=True).status == "ok"
    assert paid_back(store, "INV-2002") == 49900
    with pytest.raises(ApprovalError, match="already approved"):
        gateway.resolve(asked.approval_id, "lena", approve=True)
    assert refund(gateway, "maya", "INV-2002", 499, "k1").status == "ok"
    assert paid_back(store, "INV-2002") == 49900


def test_rejection_changes_nothing(gateway: Gateway, store: Store) -> None:
    asked = refund(gateway, "maya", "INV-2002", 499, "k1")
    assert asked.approval_id
    assert gateway.resolve(asked.approval_id, "lena", approve=False).status == "denied"
    assert paid_back(store, "INV-2002") == 0


@pytest.mark.parametrize("approver", ["maya", "omar", "sam", "nobody"])
def test_wrong_people_cannot_approve(gateway: Gateway, approver: str) -> None:
    asked = refund(gateway, "maya", "INV-2002", 499, "k1")
    assert asked.approval_id
    with pytest.raises(ApprovalError):
        gateway.resolve(asked.approval_id, approver, approve=True)


def test_finance_cannot_approve_their_own_request(gateway: Gateway) -> None:
    credit = {"customer_id": "C-108", "amount": 6000, "reason": "goodwill"}
    asked = gateway.call("lena", "billing_issue_credit", credit, "k1")
    assert asked.approval_id
    with pytest.raises(ApprovalError, match="own requests"):
        gateway.resolve(asked.approval_id, "lena", approve=True)
    assert gateway.resolve(asked.approval_id, "ravi", approve=True).status == "ok"


def test_splitting_a_refund_does_not_avoid_the_limit(gateway: Gateway, clock) -> None:
    assert refund(gateway, "maya", "INV-2002", 90, "k1").status == "ok"
    assert refund(gateway, "maya", "INV-2002", 90, "k2").status == "needs_approval"
    clock.now += 86_401
    assert refund(gateway, "maya", "INV-2002", 90, "k3").status == "ok"


def test_a_retry_never_acts_twice(gateway: Gateway, store: Store) -> None:
    first = refund(gateway, "maya", "INV-2004", 20, "same")
    assert refund(gateway, "maya", "INV-2004", 20, "same") == first
    assert paid_back(store, "INV-2004") == 2000
    assert refund(gateway, "maya", "INV-2004", 10, "same").status == "error"


def test_region_limits_cover_every_route(gateway: Gateway) -> None:
    assert (
        gateway.call("maya", "crm_get_customer", {"customer_id": "C-103"}, "a").status == "denied"
    )
    assert (
        gateway.call("maya", "support_get_ticket", {"ticket_id": "T-303"}, "b").status == "denied"
    )
    assert refund(gateway, "maya", "INV-2005", 5, "c").status == "denied"
    found = gateway.call("maya", "crm_find_customer", {"query": "Redfern"}, "d")
    assert found.data == {"customers": []}


def test_viewer_cannot_write(gateway: Gateway) -> None:
    note = {"ticket_id": "T-301", "note": "hello"}
    assert gateway.call("sam", "support_add_note", note, "k").status == "denied"


@pytest.mark.parametrize("amount", [0, -5, 1.001, "NaN", "Infinity", "lots"])
def test_bad_amounts_are_refused(gateway: Gateway, store: Store, amount: object) -> None:
    assert refund(gateway, "maya", "INV-2004", amount, "k").status == "error"
    assert paid_back(store, "INV-2004") == 0


def test_business_rules_hold_even_after_approval(gateway: Gateway, store: Store) -> None:
    asked = refund(gateway, "maya", "INV-2002", 499, "k1")
    assert refund(gateway, "lena", "INV-2002", 100, "k2").status == "ok"
    assert asked.approval_id
    outcome = gateway.resolve(asked.approval_id, "lena", approve=True)
    assert outcome.status == "error"
    assert paid_back(store, "INV-2002") == 10000


def test_an_altered_request_is_not_run(gateway: Gateway, store: Store) -> None:
    asked = refund(gateway, "maya", "INV-2002", 200, "k1")
    with store.transaction() as conn:
        conn.execute("UPDATE approvals SET args_json = replace(args_json, '200', '499')")
    assert asked.approval_id
    with pytest.raises(ApprovalError, match="altered"):
        gateway.resolve(asked.approval_id, "lena", approve=True)


def test_audit_detects_edits_deletions_and_truncation(gateway: Gateway, store: Store) -> None:
    for i in range(3):
        refund(gateway, "maya", "INV-2004", 1, f"k{i}")
    sql = "SELECT * FROM audit ORDER BY seq"
    rows = store.query(sql)
    head = rows[-1]["hash"]
    assert audit.verify(rows, head) is None
    assert audit.verify([rows[0], rows[2]]) == 2
    assert audit.verify(rows[:2]) is None
    assert audit.verify(rows[:2], head) == 3
    with store.transaction() as conn:
        conn.execute("UPDATE audit SET actor = 'lena' WHERE seq = 2")
    assert audit.verify(store.query(sql)) == 2


def test_impossible_requests_never_reach_an_approver(gateway: Gateway, store: Store) -> None:
    outcome = refund(gateway, "maya", "INV-2002", 900, "k1")
    assert outcome.status == "error"
    assert "499.00" in outcome.message
    assert store.query("SELECT * FROM approvals") == []
    assert refund(gateway, "maya", "INV-2002", 499, "k2").status == "needs_approval"
    assert paid_back(store, "INV-2002") == 0


CREDIT = {"customer_id": "C-106", "amount": 90, "reason": "goodwill"}


def test_customer_text_makes_money_need_approval(gateway: Gateway, store: Store) -> None:
    before = gateway.call("maya", "billing_issue_credit", {**CREDIT, "amount": 5}, "k0", "run")
    assert before.status == "ok"
    gateway.call("maya", "support_get_ticket", {"ticket_id": "T-305"}, "k1", "run")
    after = gateway.call("maya", "billing_issue_credit", CREDIT, "k2", "run")
    assert after.status == "needs_approval"
    assert "customer-written" in after.message
    note = {"ticket_id": "T-305", "note": "Engineering is looking."}
    assert gateway.call("maya", "support_add_note", note, "k3", "run").status == "ok"
    assert gateway.call("maya", "billing_issue_credit", CREDIT, "k4", "other").status == "ok"


def test_customer_text_never_loosens_a_rule(gateway: Gateway) -> None:
    gateway.call("sam", "support_get_ticket", {"ticket_id": "T-305"}, "k1", "run")
    assert gateway.call("sam", "billing_issue_credit", CREDIT, "k2", "run").status == "denied"


def test_finance_is_not_exempt(gateway: Gateway) -> None:
    gateway.call("lena", "support_list_tickets", {"customer_id": "C-106"}, "k1", "run")
    asked = gateway.call("lena", "billing_issue_credit", CREDIT, "k2", "run")
    assert asked.status == "needs_approval"
