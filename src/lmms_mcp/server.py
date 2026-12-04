"""The MCP server: stdio to the model's client, the control socket to LMMS.

Never write to stdout here: stdout carries the MCP messages. Logs go to stderr.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from .errors import BridgeError
from .link import LmmsLink

INSTRUCTIONS = (
    "Controls a running LMMS (a music program) through its local control socket. "
    "The user hears changes live, so make small edits."
)


@asynccontextmanager
async def lifespan(_server: MCPServer) -> AsyncIterator[LmmsLink]:
    link = LmmsLink()
    try:
        yield link
    finally:
        await link.aclose()


mcp = MCPServer("lmms", instructions=INSTRUCTIONS, lifespan=lifespan)


async def call_lmms(ctx: Context[LmmsLink], method: str, params: Mapping[str, Any] | None = None) -> Any:
    """Call one control socket method. Errors become a `ToolError` that the model can act on."""
    link = ctx.request_context.lifespan_context
    try:
        return await link.call(method, params)
    except BridgeError as exc:
        raise ToolError(exc.text) from exc


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="lmms-mcp: %(message)s")
    mcp.run()


if __name__ == "__main__":
    main()
