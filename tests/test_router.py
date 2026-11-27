import json
import subprocess
import sys

import pytest
import yaml


@pytest.fixture
def setup(tmp_path, monkeypatch):
    projects = [tmp_path / name for name in ("one", "two", "other")]
    for project in projects:
        subprocess.run(["git", "init", "-q", str(project)], check=True)
    config = tmp_path / "router.yaml"
    config.write_text(yaml.safe_dump({
        "workspaces": {str(projects[0]): "python", str(projects[1]): "sql"},
        "rules": {"local": ["rename"], "codex": ["refactor"], "high_risk": ["deploy"]},
    }), encoding="utf-8")
    monkeypatch.setenv("AI_AGENT_ROUTER_DATA_DIR", str(tmp_path / "data"))
    return projects, config


def invoke(setup, command, task=None, *, project=0, extra=()):
    projects, config = setup
    args = [sys.executable, "-m", "ai_agent_router", command, "--config", str(config),
            "--workspace", str(projects[project]), "--session", "test-session", *extra]
    if task is not None:
        args.extend(["--task", task])
    return subprocess.run(args, check=False, capture_output=True, text=True, encoding="utf-8")


@pytest.mark.parametrize(("task", "extra", "route"), [
    ("rename a variable", (), "local"),
    ("RENAME this helper", (), "local"),
    ("refactor the parser", (), "codex"),
    ("refactor the rename helper", (), "codex"),
    ("fix it", (), "diagnose"),
    ("renameable", (), "diagnose"),
    ("investigate timeout", (), "diagnose"),
    ("deploy the build", (), "diagnose"),
    ("rename then deploy", (), "diagnose"),
    ("deploy", ("--route", "codex"), "diagnose"),
    ("deploy", ("--route", "local"), "diagnose"),
    ("deploy", ("--diagnose-only",), "diagnose"),
    ("rename", ("--route", "codex"), "codex"),
    ("fix it", ("--route", "codex"), "codex"),
    ("fix it", ("--route", "local"), "diagnose"),
    ("refactor", ("--route", "local"), "diagnose"),
    ("rename", ("--route", "local"), "local"),
    ("rename", ("--diagnose-only",), "diagnose"),
    ("refactor", ("--diagnose-only",), "diagnose"),
    ("rename", ("--route", "codex", "--diagnose-only"), "diagnose"),
])
def test_route(setup, task, extra, route):
    result = invoke(setup, "route", task, extra=extra)
    assert result.returncode == 0, result.stderr
    decision = json.loads(result.stdout)
    assert decision["route"] == route
    assert decision["reason"]


def test_sessions_are_isolated_across_projects(setup):
    for index, task in enumerate(("rename first", "refactor second")):
        result = invoke(setup, "route", task, project=index)
        assert result.returncode == 0, result.stderr
    first = json.loads(invoke(setup, "status").stdout)
    second = json.loads(invoke(setup, "status", project=1).stdout)
    assert first["project_id"] != second["project_id"]
    assert first["profile"] == "python"
    assert second["profile"] == "sql"
    assert [entry["route"] for entry in first["history"]] == ["local"]
    assert [entry["route"] for entry in second["history"]] == ["codex"]
    assert "rename first" not in json.dumps(first)


def test_unlisted_workspace_is_rejected(setup):
    result = invoke(setup, "route", "rename", project=2)
    assert result.returncode == 2
    assert "workspace" in result.stderr.lower()


def test_diagnose_leaves_no_route_history(setup):
    result = invoke(setup, "diagnose")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["profile"] == "python"
    assert json.loads(invoke(setup, "status").stdout)["history"] == []


def test_benchmark_uses_expected_routes(setup, tmp_path):
    cases = tmp_path / "cases.jsonl"
    cases.write_text('{"task":"rename","expected":"local"}\n', encoding="utf-8")
    result = invoke(setup, "benchmark", extra=("--cases", str(cases)))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["passed"] == 1
