import asyncio
import json
import os
import subprocess
import sys
from datetime import timedelta

import pytest
from test_router import invoke

mcp = pytest.importorskip("mcp")


def test_mcp_stdio_uses_started_workspace_and_blocks_cloud_by_default(setup, tmp_path):
    from mcp.client.stdio import stdio_client

    projects, config = setup
    (projects[0] / "example.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "example.py"], cwd=projects[0], check=True)
    params = mcp.StdioServerParameters(
        command=sys.executable,
        args=["-m", "ai_agent_router.kilo_mcp", "--config", str(config)],
        cwd=projects[0], env={**os.environ, "AI_AGENT_ROUTER_DATA_DIR": str(tmp_path / "events")},
    )

    async def run():
        async with (
            stdio_client(params) as (read, write),
            mcp.ClientSession(read, write, read_timeout_seconds=timedelta(seconds=10)) as client,
        ):
            await client.initialize()
            assert [tool.name for tool in (await client.list_tools()).tools] == ["dispatch"]
            response = await client.call_tool(
                "dispatch", {"file": "example.py", "task": "refactor the parser"},
            )
            assert not response.isError
            result = json.loads(response.content[0].text)
            assert result["profile"] == "python"
            assert result["route"] == "codex"
            assert result["status"] == "cloud_not_enabled"
            assert "replacement" not in result

    asyncio.run(run())


def test_cli_can_resolve_cloud_route_without_sending(setup):
    result = invoke(setup, "execute", "refactor", extra=("--via", "auto", "--local-only"))
    assert result.returncode == 2, result.stderr
    assert "cloud_not_enabled" in result.stdout
