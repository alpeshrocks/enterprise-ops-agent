"""An append-only log where each entry carries the hash of the one before it.

Editing or deleting any entry breaks every later hash. The chain shows that the
log was altered; it cannot stop someone who can rewrite the whole file, which is
why `head` exists: store it somewhere else and compare.
"""

import hashlib
import json
import sqlite3
from typing import Any

GENESIS = "0" * 64


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _entry_hash(
    seq: int, ts: float, actor: str, event: str, tool: str, detail: str, prev: str
) -> str:
    return digest([seq, ts, actor, event, tool, detail, prev])


def append(
    conn: sqlite3.Connection,
    *,
    ts: float,
    actor: str,
    event: str,
    tool: str,
    detail: dict[str, Any],
) -> None:
    last = conn.execute("SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    seq, prev = (last["seq"] + 1, last["hash"]) if last else (1, GENESIS)
    text = canonical(detail)
    conn.execute(
        "INSERT INTO audit VALUES (?,?,?,?,?,?,?,?)",
        (
            seq,
            ts,
            actor,
            event,
            tool,
            text,
            prev,
            _entry_hash(seq, ts, actor, event, tool, text, prev),
        ),
    )


def verify(rows: list[sqlite3.Row], expected_head: str | None = None) -> int | None:
    """Return the sequence number of the first bad entry, or None when intact."""
    prev = GENESIS
    for position, r in enumerate(rows, start=1):
        good = _entry_hash(
            r["seq"], r["ts"], r["actor"], r["event"], r["tool"], r["detail_json"], prev
        )
        if r["seq"] != position or r["prev_hash"] != prev or r["hash"] != good:
            return position
        prev = r["hash"]
    if expected_head is not None and prev != expected_head:
        return len(rows) + 1
    return None
