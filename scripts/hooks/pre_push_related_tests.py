"""Pre-push: run the tests related to the files being pushed.

Reads git's pre-push stdin (``<local ref> <local sha> <remote ref> <remote sha>``
per line), diffs each pushed range, then runs:

- ``ruff check`` on changed Python files
- ``pytest`` on changed ``tests/test_*.py`` plus ``tests/test_<module>*.py``
  for each changed Python module
- ``vitest related`` on changed JS (source files and test files)

Branch deletions and pushes with no code changes are skipped. The full suites
still run in CI; this only stops a broken test from reaching it.
Set BAKLOG_SKIP_PRE_PUSH_TESTS=1 to skip.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ZERO_SHA = "0" * 40
JS_SUFFIXES = (".js", ".mjs")
JS_ROOTS = ("js/", "web/", "tests/", "scripts/")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout


def _base_for(repo: Path, local_sha: str, remote_sha: str) -> str | None:
    if remote_sha != ZERO_SHA:
        try:
            _git(repo, "cat-file", "-e", f"{remote_sha}^{{commit}}")
            return remote_sha
        except subprocess.CalledProcessError:
            pass
    for upstream in ("origin/main", "main"):
        try:
            return _git(repo, "merge-base", local_sha, upstream).strip()
        except subprocess.CalledProcessError:
            continue
    return None


def changed_files(repo: Path, push_lines: list[str]) -> list[str]:
    files: set[str] = set()
    for line in push_lines:
        parts = line.split()
        if len(parts) != 4:
            continue
        _local_ref, local_sha, _remote_ref, remote_sha = parts
        if local_sha == ZERO_SHA:
            continue
        base = _base_for(repo, local_sha, remote_sha)
        if not base:
            continue
        out = _git(repo, "diff", "--name-only", "--diff-filter=ACMR", base, local_sha)
        files.update(p.strip() for p in out.splitlines() if p.strip())
    return sorted(files)


def plan(files: list[str], repo: Path) -> tuple[list[str], list[str], list[str]]:
    """Return ``(ruff_targets, pytest_targets, vitest_targets)`` for changed files."""
    existing = [f for f in files if (repo / f).is_file()]
    ruff = [f for f in existing if f.endswith(".py")]
    tests_dir = repo / "tests"
    pytest_targets: set[str] = set()
    for f in ruff:
        path = Path(f)
        if path.parts[0] == "tests":
            if path.name.startswith("test_"):
                pytest_targets.add(f)
            continue
        for match in tests_dir.glob(f"test_{path.stem}*.py"):
            pytest_targets.add(match.relative_to(repo).as_posix())
    vitest = [
        f for f in existing if f.endswith(JS_SUFFIXES) and f.startswith(JS_ROOTS)
    ]
    return ruff, sorted(pytest_targets), vitest


def _python(repo: Path) -> str:
    for rel in (".venv/Scripts/python.exe", ".venv/bin/python"):
        candidate = repo / rel
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def scrubbed_env() -> dict[str, str]:
    """Hook env minus GIT_*: git sets GIT_DIR for hooks, and tests that run git
    in a temp repo would otherwise init, configure, and commit into this one."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}


def _run(label: str, cmd: list[str], repo: Path) -> bool:
    print(f"[pre-push] {label}", flush=True)
    return subprocess.run(cmd, cwd=repo, env=scrubbed_env()).returncode == 0


def main() -> int:
    if os.environ.get("BAKLOG_SKIP_PRE_PUSH_TESTS") == "1":
        print("[pre-push] BAKLOG_SKIP_PRE_PUSH_TESTS=1 - skipping related tests.")
        return 0
    repo = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    files = changed_files(repo, sys.stdin.read().splitlines())
    ruff, pytest_targets, vitest = plan(files, repo)
    if not (ruff or pytest_targets or vitest):
        print("[pre-push] No code changes to test.")
        return 0

    ok = True
    py = _python(repo)
    if ruff:
        ok &= _run(f"ruff on {len(ruff)} file(s)", [py, "-m", "ruff", "check", *ruff], repo)
    if pytest_targets:
        ok &= _run(
            f"pytest on {len(pytest_targets)} file(s)",
            [py, "-m", "pytest", "-q", *pytest_targets],
            repo,
        )
    if vitest:
        node = shutil.which("node")
        entry = repo / "node_modules" / "vitest" / "vitest.mjs"
        if node and entry.is_file():
            ok &= _run(
                f"vitest related on {len(vitest)} file(s)",
                [node, str(entry), "related", "--run", "--passWithNoTests", *vitest],
                repo,
            )
        else:
            print("[pre-push] node or node_modules missing - skipping vitest.")

    if not ok:
        print(
            "[pre-push] Related tests failed. Push aborted. "
            "Fix them, or set BAKLOG_SKIP_PRE_PUSH_TESTS=1 to push anyway.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
