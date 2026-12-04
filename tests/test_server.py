"""The MCP side: errors reach the model as tool errors, and the real process starts over stdio."""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from mcp.server import MCPServer
from mcp.server.mcpserver import Context

from fake_lmms import FakeConnection, FakeError, FakeLmms
from lmms_mcp import server as bridge
from lmms_mcp.link import LmmsLink

pytestmark = pytest.mark.anyio


def server_with_one_tool(link: LmmsLink) -> MCPServer:
    """A server with the real `call_lmms`, and one tool that uses it."""

    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[LmmsLink]:
        yield link

    mcp = MCPServer("test", lifespan=lifespan)

    @mcp.tool()
    async def undo(ctx: Context[LmmsLink]) -> dict:
        """Undo."""
        return await bridge.call_lmms(ctx, "undo")

    return mcp


async def test_a_result_reaches_the_client(fake_link: LmmsLink, fake: FakeConnection):
    fake.script = [{"undone": "Set tempo"}]
    async with Client(server_with_one_tool(fake_link), raise_exceptions=True) as client:
        result = await client.call_tool("undo", {})
    assert not result.is_error
    assert '"undone": "Set tempo"' in result.content[0].text


async def test_a_socket_error_is_a_tool_error_with_its_text(fake_link: LmmsLink, fake: FakeConnection):
    fake.script = [FakeError(-32012, "Nothing to undo.", {"reason": "nothing_to_undo"})]
    async with Client(server_with_one_tool(fake_link), raise_exceptions=True) as client:
        result = await client.call_tool("undo", {})
    assert result.is_error
    # The SDK puts "Error executing tool undo: " before the text
    assert result.content[0].text.endswith("Nothing to undo. The undo history is empty. (reason: nothing_to_undo)")


async def test_not_running_is_a_tool_error(folder: Path):
    link = LmmsLink(folder=folder, name="control")
    async with Client(server_with_one_tool(link), raise_exceptions=True) as client:
        result = await client.call_tool("undo", {})
    assert result.is_error
    assert "LMMS is not running" in result.content[0].text


async def test_the_server_has_instructions():
    async with Client(bridge.mcp, raise_exceptions=True) as client:
        await client.list_tools()
        assert "LMMS" in (client.instructions or "")


def stdio_params(folder: Path) -> tuple[StdioServerParameters, Path]:
    """Start the real bridge process. Point every platform's runtime folder rule at `folder`."""
    env = dict(os.environ)
    env.update(TMPDIR=str(folder), XDG_RUNTIME_DIR=str(folder), LOCALAPPDATA=str(folder), LMMS_CONTROL="smoke")
    runtime = LmmsLink(env=env).connection_file.parent
    params = StdioServerParameters(command=sys.executable, args=["-m", "lmms_mcp.server"], env=env)
    return params, runtime


async def test_stdio_smoke(folder: Path):
    params, runtime = stdio_params(folder)
    with FakeLmms(runtime, name="smoke") as lmms:
        async with Client(params, raise_exceptions=True) as client:
            tools = await client.list_tools()
            assert len(tools.tools) == 17
            assert "LMMS" in (client.instructions or "")
            # The bridge connects on the first call, not at start-up
            assert lmms.connections == 0
            result = await client.call_tool("set_tempo", {"bpm": 133})
        assert not result.is_error, result.content[0].text
        assert result.structured_content == {"tempo": 133}
        assert lmms.methods_called()[-1] == "set_tempo"
