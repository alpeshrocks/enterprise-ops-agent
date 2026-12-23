from opsagent.grounding import objection
from opsagent.providers import Action, Message


def act(tool: str, **arguments: object) -> Action:
    return Action(tool=tool, arguments=arguments)


def test_invented_ids_are_refused_until_looked_up() -> None:
    history = [Message(role="user", content="What plan is Brightwater on?")]
    action = act("crm_get_customer", customer_id="C-123")
    assert "crm_find_customer" in (objection(action, history) or "")
    history.append(Message(role="tool", content='{"customers": [{"id": "C-123"}]}'))
    assert objection(action, history) is None


def test_an_error_that_repeats_the_id_does_not_ground_it() -> None:
    history = [Message(role="tool", content="error: C-123 does not exist")]
    assert objection(act("crm_get_customer", customer_id="C-123"), history)


def test_refund_needs_the_invoice_read_even_when_the_user_named_it() -> None:
    history = [Message(role="user", content="Refund INV-2004 in full")]
    refund = act("billing_refund_invoice", invoice_id="INV-2004", amount=1000)
    assert "billing_get_invoice" in (objection(refund, history) or "")
    assert objection(act("billing_get_invoice", invoice_id="INV-2004"), history) is None
    history.append(Message(role="tool", content='{"id": "INV-2004", "amount": "49.00"}'))
    assert objection(refund, history) is None
