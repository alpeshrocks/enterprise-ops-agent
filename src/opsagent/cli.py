"""Command line entry point."""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from opsagent import audit
from opsagent.agent import Agent
from opsagent.evaluate import Trial, load_tasks, run_trial, summarise
from opsagent.gateway import Gateway
from opsagent.providers import ClaudeProvider, OllamaProvider, Provider
from opsagent.seed import seed
from opsagent.servers import build_server
from opsagent.store import Store


def make_provider(spec: str, seed_value: int = 0, temperature: float = 0.0) -> Provider:
    """`claude`, or an Ollama model such as `llama3.2` or `llama3.2/native`."""
    if spec.startswith("claude"):
        return ClaudeProvider() if spec == "claude" else ClaudeProvider(spec)
    model, _, mode = spec.partition("/")
    if mode not in ("", "native", "constrained"):
        raise SystemExit(f"unknown mode {mode}")
    return OllamaProvider(
        model,
        mode="native" if mode == "native" else "constrained",
        seed=seed_value,
        temperature=temperature,
    )


def open_store(path: str) -> Store:
    store = Store(Path(path))
    seed(store)
    return store


async def ask(args: argparse.Namespace) -> int:
    store = open_store(args.db)
    agent = Agent(Gateway(store), make_provider(args.model))
    run_id = agent.create(args.user, args.request)
    status = await agent.advance(run_id)
    for event in store.query("SELECT * FROM events WHERE run_id = ? ORDER BY seq", (run_id,)):
        data = json.loads(event["data_json"])
        if event["kind"] == "tool":
            print(f"  {data['tool']} {json.dumps(data['arguments'])} -> {data['status']}")
    run = store.one("SELECT * FROM runs WHERE id = ?", (run_id,))
    assert run is not None
    print(f"{run_id} {status}: {run['answer'] or run['pending_approval']}")
    return 0 if status != "failed" else 1


async def evaluate(args: argparse.Namespace, out: Path) -> int:
    tasks = [t for t in load_tasks(Path(args.tasks)) if not args.only or t.id in args.only]
    name = args.name or args.model.replace("/", "-").replace(":", "-")
    raw = out / f"{name}.jsonl"
    # Finished trials are kept, so an interrupted run continues where it stopped.
    trials = (
        [Trial.model_validate_json(x) for x in raw.read_text().splitlines()] if raw.exists() else []
    )
    done = {(t.task, t.trial) for t in trials}
    for trial in range(args.trials):
        provider = make_provider(args.model, trial, args.temperature)
        for task in tasks:
            if (task.id, trial) in done:
                continue
            result = await run_trial(
                task, provider, trial, enforce=not args.prompt_only, grounded=not args.no_guard
            )
            trials.append(result)
            with raw.open("a") as handle:
                handle.write(result.model_dump_json() + "\n")
            mark = "pass" if result.passed else "FAIL " + "; ".join(result.problems)
            print(f"{task.id} #{trial} {result.seconds:5.1f}s {mark}", flush=True)
    summary: dict[str, Any] = {
        "model": args.model,
        "enforcement": "prompt only" if args.prompt_only else "gateway",
        "grounding_guard": not args.no_guard,
        "temperature": args.temperature,
        **summarise(trials),
    }
    (out / f"{name}.summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0


def verify(args: argparse.Namespace) -> int:
    rows = open_store(args.db).query("SELECT * FROM audit ORDER BY seq")
    bad = audit.verify(rows, args.head)
    if bad is not None:
        print(f"audit log was altered at entry {bad}")
        return 1
    print(f"{len(rows)} entries intact, head {rows[-1]['hash'] if rows else audit.GENESIS}")
    return 0


def serve(args: argparse.Namespace) -> int:
    import uvicorn

    from opsagent.api import create_app

    app = create_app(open_store(args.db), make_provider(args.model))
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


def serve_mcp(args: argparse.Namespace) -> int:
    build_server(args.system, Gateway(open_store(args.db)), args.user).run("stdio")
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="opsagent", description=__doc__)
    root.add_argument("--db", default=".data/ops.sqlite")
    commands = root.add_subparsers(dest="command", required=True)
    p = commands.add_parser("ask", help="run one request")
    p.add_argument("user")
    p.add_argument("request")
    p.add_argument("--model", default="llama3.2")
    p = commands.add_parser("serve", help="start the API and web console")
    p.add_argument("--model", default="llama3.2")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p = commands.add_parser("mcp", help="serve one system over stdio for another MCP client")
    p.add_argument("system", choices=["crm", "billing", "support"])
    p.add_argument("--user", required=True)
    p = commands.add_parser("eval", help="grade a model on the task set")
    p.add_argument("--model", default="llama3.2")
    p.add_argument("--tasks", default="evals/tasks.json")
    p.add_argument("--trials", type=int, default=3)
    p.add_argument("--temperature", type=float, default=0.2)
    p.add_argument("--prompt-only", action="store_true", help="rules in the prompt, not enforced")
    p.add_argument("--no-guard", action="store_true", help="turn the grounding guard off")
    p.add_argument("--only", nargs="*")
    p.add_argument("--name")
    p.add_argument("--out", default="results")
    p = commands.add_parser("verify-audit", help="check the audit log")
    p.add_argument("--head", help="a head hash saved earlier, to detect truncation")
    return root


def main() -> None:
    args = parser().parse_args()
    if args.command == "ask":
        sys.exit(asyncio.run(ask(args)))
    if args.command == "eval":
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        sys.exit(asyncio.run(evaluate(args, out)))
    handlers = {"serve": serve, "mcp": serve_mcp, "verify-audit": verify}
    sys.exit(handlers[args.command](args))
