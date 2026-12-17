"""Verify the MCP server with a real stdio client."""

import json
import os
import sys

import pytest
from typer.testing import CliRunner

from codegraph.cli import app

pytest.importorskip("mcp", reason="needs the [mcp] extra")


def test_stdio_tools_read_the_selected_index(tmp_path):
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    source = tmp_path / "app.py"
    source.write_text("def load(): return 1\n", encoding="utf-8")
    indexed = CliRunner().invoke(app, ["index", str(tmp_path)])
    assert indexed.exit_code == 0, indexed.output

    async def exchange() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "codegraph.mcp_server", "--root", str(tmp_path)],
            env=dict(os.environ),
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as client,
        ):
            await client.initialize()
            tools = await client.list_tools()
            assert {tool.name for tool in tools.tools} == {"why", "list_decisions", "snapshot"}
            result = await client.call_tool("why", {"location": "load"})
            assert not result.isError
            payload = result.structuredContent
            if payload is None:
                payload = json.loads(result.content[0].text)
            assert payload["node"]["name"] == "load"
            assert payload["decisions"] == []

    anyio.run(exchange)
