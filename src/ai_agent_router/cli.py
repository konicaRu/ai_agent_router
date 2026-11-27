import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import yaml
from pydantic import ValidationError

from .routing import BenchmarkCase, Decision, Request, Settings, decide
from .workspace import resolve_workspace


def data_dir() -> Path:
    default = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return Path(os.environ.get("AI_AGENT_ROUTER_DATA_DIR") or default / "ai-agent-router")


def history(directory: Path, project_id: str, session: str,
            decision: Decision | None = None) -> list[dict]:
    database = directory / "history.sqlite3"
    if decision is None and not database.is_file():
        return []
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS decisions (
                id INTEGER PRIMARY KEY,
                project_id TEXT NOT NULL, session_id TEXT NOT NULL,
                route TEXT NOT NULL, reason TEXT NOT NULL
            )
        """)
        if decision is not None:
            connection.execute(
                "INSERT INTO decisions (project_id, session_id, route, reason) VALUES (?, ?, ?, ?)",
                (project_id, session, decision.route, decision.reason),
            )
            return []
        rows = connection.execute(
            "SELECT route, reason FROM decisions WHERE project_id = ? AND session_id = ? ORDER BY id",
            (project_id, session),
        )
        return [{"route": route, "reason": reason} for route, reason in rows]


def benchmark(path: Path, settings: Settings) -> dict:
    passed = 0
    total = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = BenchmarkCase.model_validate_json(line)
        actual = decide(Request(task=case.task), settings.rules)
        passed += actual.route == case.expected
        total += 1
    if total == 0:
        raise ValueError("Benchmark requires at least one case.")
    return {"passed": passed, "total": total}


def main() -> int:
    parser = argparse.ArgumentParser(prog="router")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("diagnose", "route", "benchmark", "status"):
        child = commands.add_parser(command)
        child.add_argument("--workspace", required=True)
        child.add_argument("--config", type=Path, default=data_dir() / "router.yaml")
        child.add_argument("--session", default="default")
        if command == "route":
            child.add_argument("--task", required=True)
            child.add_argument("--route", choices=("local", "codex"))
            child.add_argument("--diagnose-only", action="store_true")
        if command == "benchmark":
            child.add_argument("--cases", required=True, type=Path)
    args = parser.parse_args()

    try:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", args.session):
            raise ValueError("Invalid session identifier.")
        settings = Settings.model_validate(yaml.safe_load(args.config.read_text(encoding="utf-8")))
        workspace = resolve_workspace(args.workspace, settings.workspaces)
        result = {"project_id": workspace.project_id, "profile": workspace.profile,
                  "session_id": args.session}
        code = 0
        if args.command == "diagnose":
            result.update(workspace=str(workspace.path), git_root=True)
        elif args.command == "route":
            decision = decide(Request(task=args.task, override=args.route,
                                      diagnose_only=args.diagnose_only), settings.rules)
            history(data_dir(), workspace.project_id, args.session, decision)
            result.update(decision.model_dump())
        elif args.command == "status":
            result["history"] = history(data_dir(), workspace.project_id, args.session)
        elif args.command == "benchmark":
            scores = benchmark(args.cases, settings)
            result.update(scores)
            code = int(scores["passed"] != scores["total"])
        print(json.dumps(result))
        return code
    except (ValidationError, yaml.YAMLError):
        print("router: invalid configuration, task or benchmark case.", file=sys.stderr)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(f"router: {error}", file=sys.stderr)
    return 2
