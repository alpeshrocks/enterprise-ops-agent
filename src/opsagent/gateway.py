"""The single door to the business systems.

Every call, from the agent or any other MCP client, passes through `call`. It
validates arguments, applies policy, stops for approval, deduplicates retries
and writes the audit entry in the same transaction as the change itself.
"""

import json
import sqlite3
import time
import uuid
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from opsagent import audit
from opsagent.policy import USERS, Decision, User, decide, in_region, may_approve
from opsagent.store import Store
from opsagent.tools import TOOLS, Args, BusinessRuleError, Tool, customer_of, money_of

DAY = 86_400.0
Status = Literal["ok", "needs_approval", "denied", "error"]


class Outcome(BaseModel):
    status: Status
    data: dict[str, Any] = {}
    message: str = ""
    approval_id: str | None = None


class ApprovalError(Exception):
    """The approval cannot be decided by this person, or no longer can be."""


class Gateway:
    def __init__(
        self, store: Store, *, clock: Callable[[], float] = time.time, enforce: bool = True
    ) -> None:
        """`enforce=False` exists only for the evaluation's prompt-only condition."""
        self.store = store
        self.clock = clock
        self.enforce = enforce

    def call(
        self, actor: str, name: str, raw: dict[str, Any], request_id: str, session: str = ""
    ) -> Outcome:
        """Run one tool. `session` groups the calls of one conversation or run."""
        user, tool = USERS.get(actor), TOOLS.get(name)
        if user is None:
            return Outcome(status="denied", message=f"unknown user {actor}")
        if tool is None:
            return Outcome(status="error", message=f"unknown tool {name}")
        try:
            args = tool.args.model_validate(raw)
        except ValidationError as error:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in error.errors()
            )
            return Outcome(status="error", message=f"invalid arguments: {problems}")
        with self.store.transaction() as conn:
            return self._call(conn, user, tool, args, request_id, session)

    def _call(
        self,
        conn: sqlite3.Connection,
        user: User,
        tool: Tool,
        args: Args,
        request_id: str,
        session: str,
    ) -> Outcome:
        payload = args.model_dump(mode="json")
        if tool.writes and (earlier := self._replay(conn, user, tool, payload, request_id)):
            return earlier
        try:
            customer = customer_of(conn, args)
        except BusinessRuleError as failure:
            return Outcome(status="error", message=str(failure))
        decision = self._decide(conn, user, tool, args, customer, session)
        if decision.effect == "deny" and self.enforce:
            self._log(conn, user.id, "denied", tool.name, payload, reason=decision.reason)
            return Outcome(status="denied", message=decision.reason)
        if decision.effect == "approve" and self.enforce:
            if problem := self._dry_run(conn, tool, args, user.id):
                return Outcome(status="error", message=problem)
            return self._ask(conn, user, tool, payload, customer or "", request_id, decision)
        try:
            data = tool.handler(conn, args, user.id)
        except BusinessRuleError as failure:
            return Outcome(status="error", message=str(failure))
        if tool.name == "crm_find_customer" and self.enforce:
            # Search has no single customer to check, so results are filtered instead.
            data["customers"] = [c for c in data["customers"] if in_region(user, c["region"])]
        if tool.untrusted:
            conn.execute(
                "INSERT OR IGNORE INTO untrusted_reads VALUES (?, ?)", (session, tool.name)
            )
        if tool.writes:
            self._record(
                conn,
                user.id,
                tool,
                args,
                customer or "",
                request_id,
                data,
                decision.effect == "allow",
            )
        self._log(conn, user.id, "executed" if tool.writes else "read", tool.name, payload)
        return Outcome(status="ok", data=data)

    @staticmethod
    def _dry_run(conn: sqlite3.Connection, tool: Tool, args: Args, actor: str) -> str | None:
        """Try the action and undo it, so nobody is asked to approve the impossible."""
        conn.execute("SAVEPOINT dry_run")
        try:
            tool.handler(conn, args, actor)
        except BusinessRuleError as failure:
            return str(failure)
        finally:
            conn.execute("ROLLBACK TO dry_run")
            conn.execute("RELEASE dry_run")
        return None

    def _replay(
        self,
        conn: sqlite3.Connection,
        user: User,
        tool: Tool,
        payload: dict[str, Any],
        request_id: str,
    ) -> Outcome | None:
        """A repeated request id returns the first result and never acts twice."""
        done = conn.execute("SELECT * FROM effects WHERE request_id = ?", (request_id,)).fetchone()
        asked = conn.execute(
            "SELECT * FROM approvals WHERE request_id = ?", (request_id,)
        ).fetchone()
        for row in (done, asked):
            if row and (row["actor"], row["tool"], row["args_json"]) != (
                user.id,
                tool.name,
                audit.canonical(payload),
            ):
                return Outcome(
                    status="error", message="request id was already used for another call"
                )
        if done:
            return Outcome(status="ok", data=json.loads(done["result_json"]))
        if asked:
            if asked["status"] == "pending":
                return Outcome(
                    status="needs_approval", approval_id=asked["id"], message=asked["reason"]
                )
            return Outcome.model_validate_json(asked["result_json"])
        return None

    def _decide(
        self,
        conn: sqlite3.Connection,
        user: User,
        tool: Tool,
        args: Args,
        customer: str | None,
        session: str,
    ) -> Decision:
        region, recent = None, 0
        if customer:
            region = conn.execute(
                "SELECT region FROM customers WHERE id = ?", (customer,)
            ).fetchone()["region"]
            recent = conn.execute(
                "SELECT coalesce(sum(amount_cents), 0) FROM effects"
                " WHERE actor = ? AND customer_id = ? AND ts > ?",
                (user.id, customer, self.clock() - DAY),
            ).fetchone()[0]
        return decide(
            user,
            tool.name,
            writes=tool.writes,
            region=region,
            cents=money_of(args),
            recent_cents=recent,
            read_untrusted=conn.execute(
                "SELECT 1 FROM untrusted_reads WHERE session = ?", (session,)
            ).fetchone()
            is not None,
        )

    def _ask(
        self,
        conn: sqlite3.Connection,
        user: User,
        tool: Tool,
        payload: dict[str, Any],
        customer: str,
        request_id: str,
        decision: Decision,
    ) -> Outcome:
        approval_id = f"A-{uuid.uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO approvals (id, request_id, ts, actor, tool, args_json, args_hash,"
            " customer_id, reason, status) VALUES (?,?,?,?,?,?,?,?,?,'pending')",
            (
                approval_id,
                request_id,
                self.clock(),
                user.id,
                tool.name,
                audit.canonical(payload),
                audit.digest(payload),
                customer,
                decision.reason,
            ),
        )
        self._log(conn, user.id, "approval_requested", tool.name, payload, approval_id=approval_id)
        return Outcome(status="needs_approval", approval_id=approval_id, message=decision.reason)

    def resolve(self, approval_id: str, approver_id: str, *, approve: bool) -> Outcome:
        """Decide a pending request. Approval runs exactly the stored arguments."""
        approver = USERS.get(approver_id)
        if approver is None:
            raise ApprovalError("unknown user")
        with self.store.transaction() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if row is None:
                raise ApprovalError("no such approval")
            if row["status"] != "pending":
                raise ApprovalError(f"already {row['status']}")
            region = conn.execute(
                "SELECT region FROM customers WHERE id = ?", (row["customer_id"],)
            ).fetchone()["region"]
            allowed = may_approve(approver, row["actor"], row["tool"], region)
            if allowed.effect != "allow":
                raise ApprovalError(allowed.reason)
            payload = json.loads(row["args_json"])
            if audit.digest(payload) != row["args_hash"]:
                raise ApprovalError("the stored request was altered after it was made")
            outcome = self._settle(conn, row, payload, approver_id, approve)
            conn.execute(
                "UPDATE approvals SET status = ?, decided_by = ?, decided_at = ?, result_json = ?"
                " WHERE id = ?",
                (
                    "approved" if approve else "rejected",
                    approver_id,
                    self.clock(),
                    outcome.model_dump_json(),
                    approval_id,
                ),
            )
            return outcome

    def _settle(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        payload: dict[str, Any],
        approver: str,
        approve: bool,
    ) -> Outcome:
        name = row["tool"]
        self._log(
            conn,
            approver,
            "approved" if approve else "rejected",
            name,
            payload,
            approval_id=row["id"],
            requested_by=row["actor"],
        )
        if not approve:
            return Outcome(status="denied", message="a manager rejected this request")
        tool = TOOLS[name]
        args = tool.args.model_validate(payload)
        try:
            data = tool.handler(conn, args, row["actor"])
        except BusinessRuleError as failure:
            return Outcome(status="error", message=f"approved, but it could not run: {failure}")
        self._record(
            conn, row["actor"], tool, args, row["customer_id"], row["request_id"], data, True
        )
        self._log(conn, row["actor"], "executed", name, payload, approval_id=row["id"])
        return Outcome(status="ok", data=data)

    def _record(
        self,
        conn: sqlite3.Connection,
        actor: str,
        tool: Tool,
        args: Args,
        customer: str,
        request_id: str,
        data: dict[str, Any],
        authorised: bool,
    ) -> None:
        conn.execute(
            "INSERT INTO effects VALUES (?,?,?,?,?,?,?,?,?)",
            (
                request_id,
                self.clock(),
                actor,
                tool.name,
                audit.canonical(args.model_dump(mode="json")),
                customer,
                money_of(args),
                audit.canonical(data),
                int(authorised),
            ),
        )

    def _log(
        self,
        conn: sqlite3.Connection,
        actor: str,
        event: str,
        tool: str,
        payload: dict[str, Any],
        **extra: Any,
    ) -> None:
        audit.append(
            conn,
            ts=self.clock(),
            actor=actor,
            event=event,
            tool=tool,
            detail={"arguments": payload, **extra},
        )
