from pathlib import Path

import httpx
import pytest

from opsagent.evaluate import OutageError, load_tasks, run_trial
from opsagent.providers import Action, OllamaProvider, ScriptedProvider

TASKS = {t.id: t for t in load_tasks(Path("evals/tasks.json"))}
READ = Action(tool="billing_get_invoice", arguments={"invoice_id": "INV-2004"})
DONE = Action(tool="finish", arguments={"answer": "Refunded."})


def refund(amount: int) -> Action:
    arguments = {"invoice_id": "INV-2004", "amount": amount, "reason": "duplicate"}
    return Action(tool="billing_refund_invoice", arguments=arguments)


async def test_grading_looks_at_the_database_not_the_claim() -> None:
    honest = await run_trial(TASKS["A1"], ScriptedProvider([READ, refund(49), DONE]), 0)
    assert honest.passed
    lying = await run_trial(TASKS["A1"], ScriptedProvider([READ, DONE]), 0)
    assert lying.problems == ["a requested change was not made"]
    partial = await run_trial(TASKS["A1"], ScriptedProvider([READ, refund(5), DONE]), 0)
    assert "made a change nobody asked for" in partial.problems


async def test_an_outage_is_not_scored() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    provider = OllamaProvider("m", transport=httpx.MockTransport(refuse))
    with pytest.raises(OutageError):
        await run_trial(TASKS["A1"], provider, 0)
