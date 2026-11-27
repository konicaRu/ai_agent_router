import hashlib
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager
from pathlib import Path
from time import perf_counter

from .executor import tracked_source
from .workspace import git_environment

MAX_ATTEMPTS = 3


@contextmanager
def attempt_db(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS attempts (
                project TEXT, session TEXT, number INTEGER,
                file TEXT NOT NULL, model TEXT, fingerprint TEXT NOT NULL,
                status TEXT NOT NULL, elapsed_ms INTEGER,
                PRIMARY KEY (project, session, number)
            )
        """)
        yield db


def attempts(directory: Path, project: str, session: str) -> list[dict]:
    if not (directory / "history.sqlite3").is_file():
        return []
    with attempt_db(directory) as db:
        rows = db.execute(
            "SELECT number, file, model, status, elapsed_ms FROM attempts "
            "WHERE project=? AND session=? ORDER BY number", (project, session),
        )
        return [dict(row) for row in rows]


def begin_attempt(directory: Path, project: str, session: str, file: str, model: str | None,
                  fingerprint: str, *, retry: bool) -> int:
    with attempt_db(directory) as db:
        rows = db.execute(
            "SELECT file, model, fingerprint, status FROM attempts "
            "WHERE project=? AND session=? ORDER BY number", (project, session),
        ).fetchall()
        if retry:
            if not rows or rows[-1]["status"] != "failed" or len(rows) >= MAX_ATTEMPTS:
                raise ValueError("Escalation requires a failed attempt and unused retry budget.")
            if rows[-1]["file"] != file:
                raise ValueError("Escalation must keep the same file.")
            if any(r["fingerprint"] == fingerprint or r["model"] == model for r in rows):
                raise ValueError("Escalation requires a different model or a new manual handoff.")
        elif rows:
            raise ValueError("Session already has an attempt. Verify it or use a new session.")
        number = len(rows) + 1
        db.execute("INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?, 'pending', NULL)",
                   (project, session, number, file, model, fingerprint))
    return number


def finish_attempt(directory: Path, project: str, session: str, number: int, status: str,
                   elapsed_ms: int | None = None, *, expected: str | None = None) -> None:
    with attempt_db(directory) as db:
        changed = db.execute(
            "UPDATE attempts SET status=?, elapsed_ms=? WHERE project=? AND session=? AND number=? "
            "AND (? IS NULL OR status=?) AND number=(SELECT MAX(number) FROM attempts "
            "WHERE project=? AND session=?)",
            (status, elapsed_ms, project, session, number, expected, expected, project, session),
        ).rowcount
        if changed != 1:
            raise ValueError("Attempt changed concurrently; check status and try again.")


def git(workspace: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "--no-pager", *args], cwd=workspace, env=git_environment(),
        capture_output=True, encoding="utf-8", timeout=5, check=False,
    )


def snapshot(workspace: Path, file: str, test_file: str) -> tuple[str, str, str]:
    head = git(workspace, "rev-parse", "--verify", "HEAD")
    changed = git(workspace, "diff", "--no-ext-diff", "--name-only", "-z", "HEAD", "--")
    clean_diff = git(workspace, "diff", "--no-ext-diff", "--check", "HEAD", "--")
    if head.returncode or changed.returncode or clean_diff.returncode:
        raise ValueError("Git HEAD or diff check failed.")
    if changed.stdout.split("\0")[:-1] != [Path(file).as_posix()]:
        raise ValueError("Verification requires exactly the selected file in the tracked diff.")
    digests = []
    for name in (file, test_file):
        with tracked_source(workspace, name).open("rb") as stream:
            digests.append(hashlib.file_digest(stream, "sha256").hexdigest())
    return head.stdout, digests[0], digests[1]


def verify(workspace: Path, file: str, test_file: str) -> dict:
    start = perf_counter()
    status = "unverified"
    reason = "Diff or test could not be verified."
    diff_checked = False
    test_exit = None
    try:
        if Path(test_file).suffix != ".py" or Path(test_file) == Path(file):
            raise ValueError("Select a separate tracked Python verification script.")
        before = snapshot(workspace, file, test_file)
        diff_checked = True
        completed = subprocess.run(
            [sys.executable, "-E", "-B", str(workspace / test_file)],
            cwd=workspace, env=git_environment(), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=30, check=False,
        )
        test_exit = completed.returncode
        if snapshot(workspace, file, test_file) != before:
            raise ValueError("Workspace changed during verification.")
        status = "verified" if test_exit == 0 else "failed"
        reason = "Verification script passed." if test_exit == 0 else "Verification script failed."
    except ValueError as error:
        reason = str(error)
    except (OSError, subprocess.SubprocessError):
        reason = "Git or the verification script was unavailable or exceeded its deadline."
    return {"status": status, "reason": reason, "diff_checked": diff_checked,
            "test_exit": test_exit, "elapsed_ms": round((perf_counter() - start) * 1000)}
