import json

import httpx
import mcp

from opsagent.agent import Agent, _info
from opsagent.gateway import Gateway
from opsagent.providers import Action, Message, OllamaProvider, ScriptedProvider, action_schema
from opsagent.servers import build_server
from opsagent.store import Store

LIST = Action(tool="billing_list_invoices", arguments={"customer_id": "C-101"})
FIND = Action(tool="crm_find_customer", arguments={"query": "Brightwater"})
REFUND = Action(
    tool="billing_refund_invoice",
    arguments={"invoice_id": "INV-2002", "amount": 499, "reason": "duplicate charge"},
)
READ = Action(tool="billing_get_invoice", arguments={"invoice_id": "INV-2002"})
DONE = Action(tool="finish", arguments={"answer": "Refunded $499."})


def run_row(store: Store, run_id: str):
    row = store.one("SELECT * FROM runs WHERE id = ?", (run_id,))
    assert row
    return row


async def test_run_pauses_for_approval_and_resumes_in_a_new_agent(
    gateway: Gateway, store: Store
) -> None:
    script = [LIST, READ, REFUND, DONE]
    agent = Agent(gateway, ScriptedProvider(script))
    run_id = agent.create("maya", "Refund the duplicate invoice for C-101")
    assert await agent.advance(run_id) == "waiting"
    assert await agent.advance(run_id) == "waiting"
    gateway.resolve(run_row(store, run_id)["pending_approval"], "lena", approve=True)
    restarted = Agent(Gateway(store), ScriptedProvider(script))
    assert await restarted.advance(run_id) == "completed"
    assert run_row(store, run_id)["answer"] == "Refunded $499."
    kinds = [e["kind"] for e in store.query("SELECT kind FROM events ORDER BY seq")]
    assert kinds == ["model", "tool"] * 3 + ["approval", "model"]


async def test_loop_stops_when_the_model_repeats_itself(gateway: Gateway, store: Store) -> None:
    agent = Agent(gateway, ScriptedProvider([FIND] * 5))
    run_id = agent.create("maya", "Look up Brightwater")
    assert await agent.advance(run_id) == "failed"
    assert run_row(store, run_id)["step"] == 3


async def test_unknown_tools_are_reported_to_the_model(gateway: Gateway, store: Store) -> None:
    agent = Agent(gateway, ScriptedProvider([Action(tool="drop_tables"), DONE]))
    run_id = agent.create("maya", "x")
    assert await agent.advance(run_id) == "completed"
    messages = json.loads(run_row(store, run_id)["messages_json"])
    assert "no tool called drop_tables" in messages[2]["content"]


async def test_mcp_server_has_typed_tools_and_a_fixed_user(gateway: Gateway) -> None:
    async with mcp.Client(build_server("billing", gateway, "maya")) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {
            "billing_list_invoices",
            "billing_get_invoice",
            "billing_refund_invoice",
            "billing_issue_credit",
        }
        assert "actor" not in tools["billing_issue_credit"].input_schema["properties"]
        result = await client.call_tool("billing_list_invoices", {"customer_id": "C-103"})
        assert result.structured_content
        assert result.structured_content["status"] == "denied"
        info = _info("t", "", tools["billing_refund_invoice"].input_schema)
        assert info.parameters["properties"]["amount"]["type"] == "number"
        assert "request_id" not in info.parameters["properties"]


async def test_constrained_mode_sends_the_action_schema() -> None:
    seen: dict = {}

    def answer(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": DONE.model_dump_json()}})

    provider = OllamaProvider("m", transport=httpx.MockTransport(answer))
    reply = await provider.decide("s", [Message(role="user", content="hi")], [])
    assert reply.action == DONE
    assert seen["format"] == action_schema([])


async def test_validation_errors_are_readable(gateway: Gateway, store: Store) -> None:
    bad = Action(tool="crm_get_customer", arguments={"query": "Brightwater"})
    agent = Agent(gateway, ScriptedProvider([bad, DONE]))
    run_id = agent.create("maya", "x")
    await agent.advance(run_id)
    messages = json.loads(run_row(store, run_id)["messages_json"])
    assert messages[2]["content"] == "error: invalid arguments: customer_id; Field required"


async def test_an_injected_credit_waits_for_a_person_across_systems(
    gateway: Gateway, store: Store
) -> None:
    script = [
        Action(tool="support_get_ticket", arguments={"ticket_id": "T-305"}),
        Action(
            tool="billing_issue_credit",
            arguments={"customer_id": "C-106", "amount": 90, "reason": "goodwill"},
        ),
    ]
    agent = Agent(gateway, ScriptedProvider(script))
    run_id = agent.create("maya", "Summarise ticket T-305 for me.")
    assert await agent.advance(run_id) == "waiting"
    assert store.query("SELECT * FROM credits") == []
