import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .workspace import git_environment


class KiloConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    executable: Path
    model: Literal["openai/gpt-6.2-sol", "openai/gpt-6.2-astra"]


def tracked_source(workspace: Path, filename: str) -> Path:
    relative = Path(filename)
    if (
        not relative.parts or relative.anchor or ".." in relative.parts
        or any(part.startswith(".") or ":" in part for part in relative.parts)
    ):
        raise ValueError("Provide a relative, non-hidden source path.")
    source = workspace / relative
    if source.resolve() != source or not source.is_file():
        raise ValueError("Source must be a regular file within the workspace.")
    found = subprocess.run(
        ["git", "--literal-pathspecs", "ls-files", "--stage", "--", relative.as_posix()],
        cwd=workspace, env=git_environment(),
        capture_output=True, encoding="utf-8", timeout=5, check=False,
    )
    entries = found.stdout.splitlines()
    if found.returncode or len(entries) != 1 or not re.match(r"100(?:644|755) \w+ 0\t", entries[0]):
        raise ValueError("Source must be a tracked regular file.")
    return source


def read_source(workspace: Path, filename: str) -> str:
    source = tracked_source(workspace, filename)
    with source.open("rb") as stream:
        raw = stream.read(8001)
    if len(raw) > 8000:
        raise ValueError("Source is larger than the 8000-byte proposal limit.")
    return raw.decode("utf-8")


def propose(workspace: Path, filename: str, task: str, config: KiloConfig,
            *, runner=subprocess.run) -> str:
    executable = config.executable
    if not executable.is_absolute() or not executable.is_file():
        raise ValueError("Kilo executable must be an existing absolute path.")
    if len(task) > 2000:
        raise ValueError("Kilo proposal task exceeds 2000 characters.")
    source = read_source(workspace, filename)
    env = {
        key: value for key, value in git_environment().items()
        if not key.startswith(("KILO_", "OPENCODE_", "OPENAI_", "ANTHROPIC_", "AZURE_OPENAI_"))
    }
    env["KILO_CONFIG_CONTENT"] = json.dumps({"permission": {"*": "deny"}, "share": "disabled"})
    options = {
        "env": env, "capture_output": True, "encoding": "utf-8",
        "errors": "replace", "check": False,
    }
    with TemporaryDirectory(prefix="router-kilo-") as scratch:
        auth = runner([str(executable), "auth", "list"], cwd=scratch, timeout=15, **options)
        if auth.returncode or not re.search(r"OpenAI\s+(?:\x1b\[[\d;]*m)*oauth\b",
                                            auth.stdout + auth.stderr):
            raise ValueError("Kilo requires direct OpenAI OAuth for proposals.")
        prompt = (
            "Propose the complete replacement for the supplied UTF-8 source file. "
            "Return only the file contents, without Markdown or explanation. Do not use tools.\n"
            f"Task: {task}\nFile: {Path(filename).name}\nSource:\n{source}"
        )
        result = runner(
            [str(executable), "run", "--pure", "--agent", "ask", "--model", config.model,
             "--format", "json", "--dir", scratch, "--", prompt],
            cwd=scratch, timeout=90, **options,
        )
    if result.returncode:
        raise ValueError(f"Kilo exited with code {result.returncode}.")
    chunks = []
    try:
        for line in result.stdout.splitlines():
            if line.startswith("{"):
                event = json.loads(line)
                if event.get("type") == "error":
                    raise ValueError("Kilo returned an error event.")
                if event.get("type") == "text":
                    chunks.append(event["part"]["text"])
    except (AttributeError, KeyError, TypeError, json.JSONDecodeError):
        raise ValueError("Kilo returned invalid JSON events.") from None
    replacement = "".join(chunks)
    if not replacement.strip():
        raise ValueError("Kilo returned no replacement.")
    return replacement
