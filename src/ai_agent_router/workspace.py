import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Workspace:
    path: Path
    project_id: str
    profile: str


def canonical(path: str) -> Path:
    candidate = Path(path)
    if not candidate.is_absolute():
        raise ValueError("Workspace paths must be absolute.")
    return candidate.resolve()


def git_environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def resolve_workspace(path: str, allowed: dict[str, str]) -> Workspace:
    resolved = canonical(path)
    profiles = {}
    for root, profile in allowed.items():
        canonical_root = canonical(root)
        if canonical_root in profiles:
            raise ValueError("Duplicate canonical workspace in configuration.")
        profiles[canonical_root] = profile
    if resolved not in profiles or not resolved.is_dir():
        raise ValueError("Workspace is unavailable or is not explicitly allowed.")

    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=resolved, env=git_environment(),
        capture_output=True, encoding="utf-8", errors="replace", timeout=5, check=False,
    )
    if result.returncode or canonical(result.stdout.strip()) != resolved:
        raise ValueError("Workspace must be the root of a Git worktree.")
    project_id = hashlib.sha256(os.path.normcase(str(resolved)).encode("utf-8")).hexdigest()
    return Workspace(resolved, project_id, profiles[resolved])
