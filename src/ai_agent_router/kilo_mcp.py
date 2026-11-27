import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from mcp.server.fastmcp import FastMCP


def serve(workspace: Path, config: Path, *, allow_codex: bool) -> None:
    server = FastMCP("AI Agent Router", instructions=(
        "Call dispatch once per requested coding task. Give the relative source file and task "
        "as stated by the user. Report the selected model, outcome and proposal from the tool."
    ))

    @server.tool()
    async def dispatch(file: str, task: str) -> dict:
        """Route a task for one filename in this workspace; return an edit proposal."""
        if not (0 < len(file) <= 512 and 0 < len(task) <= 2000):
            return {"status": "invalid_input", "reason": "Provide a file and a concise task."}
        args = [
            sys.executable, "-X", "utf8", "-m", "ai_agent_router", "execute", "--via", "auto",
            "--workspace", str(workspace), "--config", str(config), "--session", uuid4().hex,
            f"--file={file}", f"--task={task}",
        ]
        if not allow_codex:
            args.append("--local-only")
        try:
            result = await asyncio.to_thread(
                subprocess.run, args, cwd=workspace, stdin=subprocess.DEVNULL,
                capture_output=True, timeout=120, encoding="utf-8", errors="replace", check=False,
            )
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "reason": "The router did not finish in time."}
        if result.stdout:
            return json.loads(result.stdout)
        return {"status": "router_error", "reason": result.stderr.strip()[:500]}

    server.run(transport="stdio")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AI Agent Router as a Kilo MCP tool.")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--allow-codex", action="store_true")
    args = parser.parse_args()
    if not args.config.is_absolute():
        parser.error("--config must be absolute")
    serve(Path.cwd().resolve(), args.config, allow_codex=args.allow_codex)


if __name__ == "__main__":
    main()
