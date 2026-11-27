import json
import subprocess

import pytest
from test_router import invoke


def test_verification_uses_real_test_results(setup):
    projects, _ = setup
    workspace = projects[0]
    padding = "# Synthetic source padding\n" * 400
    (workspace / "calc.py").write_text(padding + "VALUE = 0\n", encoding="utf-8")
    (workspace / "check.py").write_text(
        "from calc import VALUE\nassert VALUE == 1\n", encoding="utf-8",
    )
    subprocess.run(["git", "add", "calc.py", "check.py"], cwd=workspace, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "commit", "-qm", "fixture"], cwd=workspace, check=True,
    )
    handoff = invoke(setup, "execute", "Fix VALUE", extra=("--file", "calc.py"))
    assert handoff.returncode == 0, handoff.stderr
    unchanged = invoke(setup, "verify", extra=("--test-file", "check.py"))
    assert unchanged.returncode == 2
    assert json.loads(unchanged.stdout)["status"] == "unverified"
    (workspace / "calc.py").write_text(padding + "VALUE = 2\n", encoding="utf-8")
    (workspace / "check.py").write_text("assert True\n", encoding="utf-8")
    edited_check = invoke(setup, "verify", extra=("--test-file", "check.py"))
    assert edited_check.returncode == 2
    assert json.loads(edited_check.stdout)["test_exit"] is None
    subprocess.run(["git", "restore", "check.py"], cwd=workspace, check=True)
    failed = invoke(setup, "verify", extra=("--test-file", "check.py"))
    assert failed.returncode == 1, failed.stderr
    assert json.loads(failed.stdout)["status"] == "failed"
    (workspace / "calc.py").write_text(padding + "VALUE = 1\n", encoding="utf-8")
    verified = invoke(setup, "verify", extra=("--test-file", "check.py"))
    assert verified.returncode == 0, verified.stderr
    assert json.loads(verified.stdout)["status"] == "verified"
    first = json.loads(invoke(setup, "status").stdout)
    second = json.loads(invoke(setup, "status", project=1).stdout)
    assert first["attempts"][0]["status"] == "verified"
    assert second.get("attempts", []) == []


def test_attempts_require_failure_and_allow_only_two_escalations(tmp_path):
    from ai_agent_router.verification import begin_attempt, finish_attempt

    args = (tmp_path, "project", "session")
    assert begin_attempt(*args, "calc.py", "sol", "one", retry=False) == 1
    with pytest.raises(ValueError):
        begin_attempt(*args, "calc.py", "astra", "two", retry=True)
    finish_attempt(*args, 1, "failed")
    with pytest.raises(ValueError):
        begin_attempt(*args, "calc.py", "sol", "one", retry=True)
    assert begin_attempt(*args, "calc.py", "astra", "two", retry=True) == 2
    finish_attempt(*args, 2, "failed")
    assert begin_attempt(*args, "calc.py", None, "three", retry=True) == 3
    finish_attempt(*args, 3, "failed")
    with pytest.raises(ValueError):
        begin_attempt(*args, "calc.py", "other", "four", retry=True)
