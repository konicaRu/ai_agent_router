import json
import subprocess

import pytest


@pytest.fixture
def repo(tmp_path):
    workspace = tmp_path / "project"
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    source = workspace / "example.py"
    source.write_text("VALUE = 0\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(workspace), "add", "example.py"], check=True)
    return workspace


def test_kilo_proposes_replacement_without_editing_workspace(repo, tmp_path, monkeypatch):
    from ai_agent_router.executor import KiloConfig, propose

    executable = tmp_path / "kilo.exe"
    executable.touch()
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        assert kwargs["cwd"] != repo
        assert "OPENAI_API_KEY" not in kwargs["env"]
        if args[1:3] == ["auth", "list"]:
            return subprocess.CompletedProcess(args, 0, "•  OpenAI oauth\n", "")
        assert ["--agent", "ask"] == args[3:5]
        assert '"*": "deny"' in kwargs["env"]["KILO_CONFIG_CONTENT"]
        assert "VALUE = 0" in args[-1]
        event = {"type": "text", "part": {"text": "VALUE = 1\n"}}
        return subprocess.CompletedProcess(args, 0, json.dumps(event), "")

    result = propose(repo, "example.py", "Return the updated source", KiloConfig(
        executable=executable, model="openai/gpt-6.2-sol",
    ), runner=run)
    assert len(calls) == 2
    assert result == "VALUE = 1\n"
    assert (repo / "example.py").read_text(encoding="utf-8") == "VALUE = 0\n"


@pytest.mark.parametrize("filename", ["../example.py", ".env", "untracked.py"])
def test_rejects_files_outside_the_selection(repo, filename):
    from ai_agent_router.executor import read_source

    (repo / "untracked.py").write_text("private", encoding="utf-8")
    with pytest.raises(ValueError):
        read_source(repo, filename)


def test_requires_oauth_before_request(repo, tmp_path):
    from ai_agent_router.executor import KiloConfig, propose

    executable = tmp_path / "kilo.exe"
    executable.touch()

    def run(args, **_kwargs):
        assert args[1:] == ["auth", "list"]
        return subprocess.CompletedProcess(args, 0, "•  OpenAI api", "")

    with pytest.raises(ValueError, match="OAuth"):
        propose(repo, "example.py", "Fix a value", KiloConfig(
            executable=executable, model="openai/gpt-6.2-sol",
        ), runner=run)
