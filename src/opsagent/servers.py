"""One MCP server per business system, each bound to a signed-in user.

The user is fixed when the server is built, not passed as an argument, so a
model cannot ask to act as someone else.
"""

import inspect
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from opsagent.gateway import Gateway, Outcome
from opsagent.tools import TOOLS, System, Tool

SYSTEMS: tuple[System, ...] = ("crm", "billing", "support")


def build_server(
    system: System, gateway: Gateway, actor: str, session: str | None = None
) -> MCPServer:
    """Servers that share a `session` also share what it has read."""
    session = session or uuid.uuid4().hex
    server = MCPServer(
        f"ops-{system}",
        version="0.1.0",
        instructions=(
            "Calls run with the signed-in user's permissions. A status of needs_approval means a "
            "person must decide first; do not retry it."
        ),
    )
    for tool in TOOLS.values():
        if tool.system == system:
            server.tool(
                name=tool.name,
                description=tool.description,
                annotations=ToolAnnotations(
                    readOnlyHint=not tool.writes, destructiveHint=tool.writes, openWorldHint=False
                ),
            )(_handler(tool, gateway, actor, session))
    return server


def _handler(
    tool: Tool, gateway: Gateway, actor: str, session: str
) -> Callable[..., Awaitable[Outcome]]:
    """Build a function whose signature is the tool's argument model.

    The SDK derives the input schema from a signature, so this keeps `tools.py`
    as the only place arguments are described.
    """

    async def handle(**arguments: Any) -> Outcome:
        request_id = arguments.pop("request_id") or uuid.uuid4().hex
        return gateway.call(actor, tool.name, arguments, request_id, session)

    parameters = [
        inspect.Parameter(
            name,
            inspect.Parameter.KEYWORD_ONLY,
            annotation=Annotated[info.annotation, info],
            default=inspect.Parameter.empty if info.is_required() else info.default,
        )
        for name, info in tool.args.model_fields.items()
    ]
    parameters.append(
        inspect.Parameter("request_id", inspect.Parameter.KEYWORD_ONLY, annotation=str, default="")
    )
    handle.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        parameters, return_annotation=Outcome
    )
    handle.__annotations__ = {p.name: p.annotation for p in parameters} | {"return": Outcome}
    handle.__name__ = tool.name
    return handle
