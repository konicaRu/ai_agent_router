import subprocess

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
