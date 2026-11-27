import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from time import perf_counter

import yaml
from pydantic import ValidationError

from .classifier import route_task
from .dispatch import propose_local, select_codex
from .executor import propose, tracked_source
from .routing import BenchmarkCase, Decision, Request, Settings, decide
from .verification import MAX_ATTEMPTS, attempts, begin_attempt, finish_attempt, verify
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


async def benchmark(path: Path, settings: Settings, compare_lmstudio: bool) -> dict:
    cases = [
        BenchmarkCase.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    if not cases:
        raise ValueError("Benchmark requires at least one case.")
    if compare_lmstudio and settings.lmstudio is None:
        raise ValueError("Benchmark comparison requires lmstudio configuration.")
    requests = [Request(task=case.task) for case in cases]
    baseline = [decide(request, settings.rules).route for request in requests]
    report = {
        "passed": sum(route == case.expected for route, case in zip(baseline, cases)),
        "total": len(cases),
    }
    if not compare_lmstudio:
        return report

    outcomes = Counter()
    latencies = []
    mismatches = []
    for index, (request, case) in enumerate(zip(requests, cases), start=1):
        start = perf_counter()
        result = await route_task(request, settings.rules, settings.lmstudio)
        if result.outcome != "rules":
            latencies.append(perf_counter() - start)
        outcomes[result.outcome] += 1
        if result.decision.route != case.expected:
            mismatches.append({"case": index, "expected": case.expected,
                               "actual": result.decision.route})
    latencies.sort()
    comparison = {
        "passed": len(cases) - len(mismatches),
        "outcomes": dict(outcomes),
        "mismatches": mismatches,
    }
    if latencies:
        for percentile in (50, 95):
            sample = latencies[math.ceil(len(latencies) * percentile / 100) - 1]
            comparison[f"p{percentile}_ms"] = round(sample * 1000, 1)
    report["lmstudio"] = comparison
    return report


def main() -> int:
    parser = argparse.ArgumentParser(prog="router")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("diagnose", "route", "benchmark", "status", "execute", "verify"):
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
            child.add_argument("--compare-lmstudio", action="store_true")
        if command == "execute":
            child.add_argument("--task", required=True)
            child.add_argument("--file")
            child.add_argument("--via", choices=("auto", "manual", "kilo"), default="manual")
            child.add_argument("--retry", action="store_true")
            child.add_argument("--local-only", action="store_true")
        if command == "verify":
            child.add_argument("--test-file", required=True)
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
            request = Request(task=args.task, override=args.route, diagnose_only=args.diagnose_only)
            decision = asyncio.run(route_task(request, settings.rules, settings.lmstudio)).decision
            history(data_dir(), workspace.project_id, args.session, decision)
            result.update(decision.model_dump())
        elif args.command == "status":
            result["history"] = history(data_dir(), workspace.project_id, args.session)
            result["attempts"] = attempts(data_dir(), workspace.project_id, args.session)
        elif args.command == "benchmark":
            scores = asyncio.run(benchmark(args.cases, settings, args.compare_lmstudio))
            result.update(scores)
            measured = scores.get("lmstudio", scores)
            code = int(measured["passed"] != scores["total"])
        elif args.command == "execute":
            automatic = args.via == "auto"
            request = Request(task=args.task, override=None if automatic else "codex")
            decision = asyncio.run(route_task(
                request, settings.rules, settings.lmstudio if automatic else None,
            )).decision
            if automatic:
                result.update(decision.model_dump())
            if decision.route == "diagnose":
                result.update(status="needs_diagnostics" if automatic else "blocked",
                              reason=decision.reason)
                code = 2
            elif args.local_only and (
                args.via == "kilo" or (automatic and (decision.route == "codex" or args.retry))
            ):
                result.update(status="cloud_not_enabled", reason="Cloud dispatch is disabled.")
                code = 2
            elif args.via == "manual" and not args.file and not args.retry:
                result.update(status="handoff", task=request.task, workspace=str(workspace.path))
            else:
                if not args.file:
                    raise ValueError("Provide --file to select and track the source file.")
                tracked_source(workspace.path, args.file)
                file = Path(args.file).as_posix()
                scope = (data_dir(), workspace.project_id, args.session)
                used = {
                    row["model"] for row in attempts(*scope)
                    if row["model"] is not None
                } if args.retry and automatic else set()
                local_model = f"lmstudio/{settings.lmstudio.model}" if settings.lmstudio else None
                local = (automatic and decision.route == "local" and not args.retry)
                model = None
                if local:
                    if local_model is None:
                        raise ValueError("The local route requires lmstudio configuration.")
                    model = local_model
                elif args.via != "manual":
                    if settings.kilo is None:
                        raise ValueError("The Codex route requires Kilo configuration.")
                    model = select_codex(settings.kilo.model, used)
                    if automatic and decision.route == "local":
                        result.update(route="codex", reason="Escalating after failed local attempt.")
                fingerprint = hashlib.sha256(
                    json.dumps([model, file, request.task]).encode("utf-8"),
                ).hexdigest()
                number = begin_attempt(*scope, file, model, fingerprint, retry=args.retry)
                if model is None:
                    result.update(status="handoff", task=request.task, workspace=str(workspace.path))
                else:
                    try:
                        if local:
                            replacement = asyncio.run(propose_local(
                                workspace.path, file, request.task, settings.lmstudio.model,
                            ))
                        else:
                            kilo = settings.kilo.model_copy(update={"model": model})
                            replacement = propose(workspace.path, file, request.task, kilo)
                    except (OSError, ValueError, subprocess.SubprocessError):
                        finish_attempt(*scope, number, "failed", expected="pending")
                        raise
                    result.update(status="proposal", replacement=replacement)
                result.update(attempt=number, file=file, model=model)
                finish_attempt(*scope, number, result["status"], expected="pending")
        elif args.command == "verify":
            scope = (data_dir(), workspace.project_id, args.session)
            history_rows = attempts(*scope)
            if not history_rows or history_rows[-1]["status"] in {"pending", "verifying"}:
                raise ValueError("Verification requires a finished proposal or manual handoff.")
            attempt = history_rows[-1]
            number = attempt["number"]
            finish_attempt(*scope, number, "verifying", expected=attempt["status"])
            checks = verify(workspace.path, attempt["file"], args.test_file)
            finish_attempt(*scope, number, checks["status"], checks["elapsed_ms"],
                           expected="verifying")
            result.update(checks, attempt=number, model=attempt["model"], file=attempt["file"])
            result["escalations_left"] = MAX_ATTEMPTS - number
            code = {"verified": 0, "failed": 1, "unverified": 2}[checks["status"]]
        print(json.dumps(result))
        return code
    except (ValidationError, yaml.YAMLError):
        print("router: invalid configuration, task or benchmark case.", file=sys.stderr)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(f"router: {error}", file=sys.stderr)
    return 2
