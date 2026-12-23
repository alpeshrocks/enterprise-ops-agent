import httpx
import pytest

from opsagent.api import create_app
from opsagent.auth import LIFETIME, Tokens
from opsagent.providers import Action, ScriptedProvider
from opsagent.store import Store

SCRIPT = [
    Action(tool="billing_get_invoice", arguments={"invoice_id": "INV-2002"}),
    Action(
        tool="billing_refund_invoice",
        arguments={"invoice_id": "INV-2002", "amount": 499, "reason": "duplicate charge"},
    ),
    Action(tool="finish", arguments={"answer": "Refunded."}),
]


class Api:
    def __init__(self, store: Store) -> None:
        self.app = create_app(store, ScriptedProvider(SCRIPT))
        transport = httpx.ASGITransport(app=self.app)
        self.http = httpx.AsyncClient(transport=transport, base_url="http://test")

    async def as_user(self, user: str) -> dict[str, str]:
        reply = await self.http.post("/api/session", json={"user": user})
        return {"authorization": f"Bearer {reply.json()['token']}"}

    async def settle(self) -> None:
        await self.app.state.worker.drain()


@pytest.fixture
def api(store: Store) -> Api:
    return Api(store)


async def test_request_approve_finish(api: Api) -> None:
    maya, lena = await api.as_user("maya"), await api.as_user("lena")
    body = {"request": "Refund INV-2002"}
    run_id = (await api.http.post("/api/runs", json=body, headers=maya)).json()["id"]
    await api.settle()
    mine = (await api.http.get("/api/approvals", headers=maya)).json()[0]
    assert mine["can_decide"] is False
    url = f"/api/approvals/{mine['id']}"
    refused = await api.http.post(url, json={"approve": True}, headers=maya)
    assert refused.status_code == 409
    assert (await api.http.post(url, json={"approve": True}, headers=lena)).status_code == 200
    await api.settle()
    run = (await api.http.get(f"/api/runs/{run_id}", headers=maya)).json()
    assert (run["status"], run["answer"]) == ("completed", "Refunded.")
    log = (await api.http.get("/api/audit", headers=lena)).json()
    assert log["broken_at"] is None
    assert [e["event"] for e in log["entries"]][:2] == ["executed", "approved"]


async def test_people_only_see_what_they_should(api: Api) -> None:
    maya, omar = await api.as_user("maya"), await api.as_user("omar")
    run_id = (await api.http.post("/api/runs", json={"request": "abc"}, headers=maya)).json()["id"]
    await api.settle()
    assert (await api.http.get(f"/api/runs/{run_id}", headers=omar)).status_code == 404
    assert (await api.http.get("/api/runs", headers=omar)).json() == []
    assert (await api.http.get("/api/approvals", headers=omar)).json() == []
    assert (await api.http.get("/api/audit", headers=omar)).status_code == 403


async def test_no_token_no_access(api: Api) -> None:
    for header in ({}, {"authorization": "Bearer x.y"}, {"authorization": "Bearer é"}):
        encoded = {k: v.encode() for k, v in header.items()}
        assert (await api.http.get("/api/runs", headers=encoded)).status_code == 401


def test_tokens_reject_tampering_and_expiry() -> None:
    tokens = Tokens("k")
    token = tokens.issue("maya", now=1000.0)
    assert tokens.read(token, now=1001.0) == "maya"
    assert tokens.read(token, now=1001.0 + LIFETIME) is None
    assert Tokens("other").read(token, now=1001.0) is None
    body, _, signature = tokens.issue("lena", now=1000.0).partition(".")
    assert tokens.read(f"{body}.{token.partition('.')[2]}", now=1001.0) is None
    assert signature
