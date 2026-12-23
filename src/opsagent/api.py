"""HTTP API for the console. Identity always comes from the token, never the body."""

import asyncio
import json
import logging
import os
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from opsagent import audit
from opsagent.agent import Agent
from opsagent.auth import Tokens
from opsagent.gateway import ApprovalError, Gateway
from opsagent.policy import USERS, User, in_region, may_approve
from opsagent.providers import Provider
from opsagent.store import Store

log = logging.getLogger("opsagent")
WEB = Path(__file__).resolve().parents[2] / "web" / "dist"


class SignIn(BaseModel):
    user: str


class NewRun(BaseModel):
    request: str = Field(min_length=3, max_length=2000)


class Verdict(BaseModel):
    approve: bool


class Worker:
    """Runs agents one at a time, because a laptop serves one local model."""

    def __init__(self, agent: Agent) -> None:
        self.agent = agent
        self._gate = asyncio.Semaphore(1)
        self._tasks: set[asyncio.Task[None]] = set()

    def start(self, run_id: str) -> None:
        task = asyncio.create_task(self._drive(run_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _drive(self, run_id: str) -> None:
        async with self._gate:
            try:
                await self.agent.advance(run_id)
            except Exception:
                log.exception("run %s crashed", run_id)
                with self.agent.store.transaction() as conn:
                    conn.execute(
                        "UPDATE runs SET status = 'failed', answer = 'Internal error' WHERE id = ?",
                        (run_id,),
                    )

    async def drain(self) -> None:
        await asyncio.gather(*self._tasks, return_exceptions=True)


def sees_everything(user: User) -> bool:
    return user.role in ("finance_manager", "viewer")


def create_app(store: Store, provider: Provider, *, secret: str | None = None) -> FastAPI:
    gateway = Gateway(store)
    worker = Worker(Agent(gateway, provider))
    tokens = Tokens(secret or os.environ.get("OPSAGENT_SECRET"))

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # A run interrupted by a crash continues; request ids stop it acting twice.
        for row in store.query("SELECT id FROM runs WHERE status = 'running'"):
            worker.start(row["id"])
        yield

    app = FastAPI(title="Enterprise operations agent", lifespan=lifespan)
    app.state.worker = worker

    def current(request: Request) -> User:
        header = request.headers.get("authorization", "")
        name = tokens.read(header.removeprefix("Bearer "))
        if name is None or name not in USERS:
            raise HTTPException(401, "sign in first")
        return USERS[name]

    Me = Annotated[User, Depends(current)]  # noqa: N806

    @app.get("/api/users")
    async def users() -> list[dict[str, str]]:
        return [{"id": u.id, "title": u.title} for u in USERS.values()]

    @app.post("/api/session")
    async def sign_in(body: SignIn) -> dict[str, str]:
        if body.user not in USERS:
            raise HTTPException(404, "unknown user")
        return {"token": tokens.issue(body.user)}

    @app.post("/api/runs", status_code=201)
    async def new_run(body: NewRun, me: Me) -> dict[str, str]:
        run_id = worker.agent.create(me.id, body.request)
        worker.start(run_id)
        return {"id": run_id}

    @app.get("/api/runs")
    async def runs(me: Me) -> list[dict[str, Any]]:
        rows = store.query(
            "SELECT id, ts, actor, request, model, status, step FROM runs"
            " WHERE ? OR actor = ? ORDER BY ts DESC LIMIT 50",
            (sees_everything(me), me.id),
        )
        return [dict(r) for r in rows]

    @app.get("/api/runs/{run_id}")
    async def run(run_id: str, me: Me) -> dict[str, Any]:
        row = store.one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None or not (sees_everything(me) or row["actor"] == me.id):
            raise HTTPException(404, "no such run")
        events = store.query("SELECT * FROM events WHERE run_id = ? ORDER BY seq", (run_id,))
        keys = ("id", "ts", "actor", "request", "model", "status", "step", "answer")
        return {
            **{k: row[k] for k in keys},
            "pending_approval": row["pending_approval"],
            "events": [_event(e) for e in events],
        }

    @app.get("/api/approvals")
    async def approvals(me: Me) -> list[dict[str, Any]]:
        rows = store.query(
            "SELECT a.*, c.name AS customer, c.region FROM approvals a"
            " JOIN customers c ON c.id = a.customer_id ORDER BY a.ts DESC LIMIT 50"
        )
        return [_approval(r, me) for r in rows if in_region(me, r["region"])]

    @app.post("/api/approvals/{approval_id}")
    async def decide(approval_id: str, body: Verdict, me: Me) -> dict[str, Any]:
        try:
            outcome = gateway.resolve(approval_id, me.id, approve=body.approve)
        except ApprovalError as error:
            raise HTTPException(409, str(error)) from error
        waiting = store.one("SELECT id FROM runs WHERE pending_approval = ?", (approval_id,))
        if waiting:
            worker.start(waiting["id"])
        return outcome.model_dump()

    @app.get("/api/audit")
    async def audit_log(me: Me) -> dict[str, Any]:
        if not sees_everything(me):
            raise HTTPException(403, "only finance and auditors can read the audit log")
        rows = store.query("SELECT * FROM audit ORDER BY seq")
        entries = [
            {
                **{k: r[k] for k in ("seq", "ts", "actor", "event", "tool", "hash")},
                "detail": json.loads(r["detail_json"]),
            }
            for r in rows[-200:]
        ]
        return {"broken_at": audit.verify(rows), "entries": entries[::-1]}

    if WEB.is_dir():
        app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app


def _event(row: sqlite3.Row) -> dict[str, Any]:
    return {
        **{k: row[k] for k in ("seq", "kind", "ts", "latency_ms")},
        "data": json.loads(row["data_json"]),
    }


def _approval(row: sqlite3.Row, me: User) -> dict[str, Any]:
    keys = ("id", "ts", "actor", "tool", "reason", "status", "decided_by", "customer")
    allowed = may_approve(me, row["actor"], row["tool"], row["region"])
    return {
        **{k: row[k] for k in keys},
        "arguments": json.loads(row["args_json"]),
        "can_decide": row["status"] == "pending" and allowed.effect == "allow",
    }
