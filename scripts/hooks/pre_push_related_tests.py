"""Pre-push: run the tests related to the files being pushed.

Reads git's pre-push stdin (``<local ref> <local sha> <remote ref> <remote sha>``
per line), diffs each pushed range, then runs:

- ``ruff check`` on changed Python files
- ``pytest`` on changed ``tests/test_*.py`` plus ``tests/test_<module>*.py``
  for each changed Python module
- ``vitest related`` on changed JS (source files and test files)

Branch deletions and pushes with no code changes are skipped. Refs not checked
out at ``HEAD`` (for example ``git push origin other-branch``) and refs with no
resolvable base log a skip note rather than testing the wrong checkout.
The full suites still run in CI; this only stops a broken test from reaching it.
Set BAKLOG_SKIP_PRE_PUSH_TESTS=1 to skip.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ZERO_SHA = "0" * 40
PYTEST_NO_TESTS_COLLECTED = 5
JS_SUFFIXES = (".js", ".mjs")
JS_ROOTS = ("js/", "web/", "tests/", "scripts/")
FEED_FILES = {"web/free-claims.json", "curated/free_claims.fallback.json"}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout


def _head_sha(repo: Path) -> str | None:
    try:
        return _git(repo, "rev-parse", "--verify", "HEAD").strip()
    except subprocess.CalledProcessError:
        return None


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


def changed_files(
    repo: Path, push_lines: list[str], *, skip_notes: list[str] | None = None
) -> list[str]:
    files: set[str] = set()
    head = _head_sha(repo)
    for line in push_lines:
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, _remote_ref, remote_sha = parts
        if local_sha == ZERO_SHA:
            continue
        if head and local_sha != head:
            if skip_notes is not None:
                skip_notes.append(
                    f"{local_ref} ({local_sha[:7]}) is not checked out at HEAD "
                    "- skipping working-tree checks (CI runs full suite)."
                )
            continue
        base = _base_for(repo, local_sha, remote_sha)
        if not base:
            if skip_notes is not None:
                skip_notes.append(
                    f"Could not resolve base commit for {local_ref} ({local_sha[:7]}) "
                    "- skipping related tests (CI runs full suite)."
                )
            continue
        out = _git(repo, "diff", "-z", "--name-only", "--no-renames", "--diff-filter=ACMRD", base, local_sha)
        files.update(p for p in out.split("\0") if p)
    return sorted(files)


def plan(files: list[str], repo: Path) -> tuple[list[str], list[str], list[str]]:
    """Return ``(ruff_targets, pytest_targets, vitest_targets)`` for changed files."""
    existing = [f for f in files if (repo / f).is_file()]
    ruff = [f for f in existing if f.endswith(".py")]
    tests_dir = repo / "tests"
    pytest_targets: set[str] = set()
    for f in files:
        if not f.endswith(".py"):
            continue
        path = Path(f)
        present = (repo / f).is_file()
        if path.parts[0] == "tests":
            if present and path.name.startswith("test_"):
                pytest_targets.add(f)
            continue
        for match in tests_dir.glob(f"test_{path.stem}*.py"):
            pytest_targets.add(match.relative_to(repo).as_posix())

    vitest = [
        f for f in existing if f.endswith(JS_SUFFIXES) and f.startswith(JS_ROOTS)
    ]
    if FEED_FILES.intersection(files):
        for name in ("tests/test_claims_feed_validate.py",):
            if (repo / name).is_file():
                pytest_targets.add(name)
        feed_test = "tests/coderabbit-scores-0937.test.js"
        if (repo / feed_test).is_file() and feed_test not in vitest:
            vitest.append(feed_test)

    deleted_py = [f for f in files if f.endswith(".py") and not (repo / f).is_file()]
    deleted_js = [
        f for f in files
        if f.endswith(JS_SUFFIXES) and f.startswith(JS_ROOTS) and not (repo / f).is_file()
    ]
    # Deleted modules are no longer in the dependency graph. Find remaining
    # tests that still refer to them, and run conventionally named JS tests.
    if deleted_py or deleted_js:
        test_files = [
            p for p in tests_dir.rglob("*")
            if p.is_file() and (
                (p.suffix == ".py" and p.name.startswith("test_"))
                or p.name.endswith((".test.js", ".test.mjs", ".spec.js", ".spec.mjs"))
            )
        ] if tests_dir.is_dir() else []
        for test in test_files:
            rel = test.relative_to(repo).as_posix()
            try:
                content = test.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if test.suffix == ".py":
                for deleted in deleted_py:
                    module = Path(deleted).with_suffix("").as_posix()
                    dotted = module.replace("/", ".")
                    if dotted in content or deleted in content or _imports_from_parent(content, module):
                        pytest_targets.add(rel)
            else:
                for deleted in deleted_js:
                    stem = Path(deleted).stem
                    module = Path(deleted).with_suffix("").as_posix()
                    if (
                        test.name in (f"{stem}.test.js", f"{stem}.test.mjs", f"{stem}.spec.js", f"{stem}.spec.mjs")
                        or Path(deleted).name in content
                        or module in content
                    ):
                        vitest.append(rel)
    return ruff, sorted(pytest_targets), sorted(set(vitest), key=vitest.index)


def _imports_from_parent(content: str, module: str) -> bool:
    """Detect ``from package import deleted_module`` references."""
    parent, _, name = module.rpartition("/")
    if not parent:
        return False
    dotted = parent.replace("/", ".")
    pattern = rf"from\s+{re.escape(dotted)}\s+import\s+(?:\([^)]*|\[[^\]]*\]|[^\n]*)"
    for match in re.finditer(pattern, content):
        if re.search(rf"\b{re.escape(name)}\b", match.group(0)):
            return True
    return False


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


def _run(
    label: str, cmd: list[str], repo: Path, *, ok_codes: tuple[int, ...] = (0,)
) -> bool:
    print(f"[pre-push] {label}", flush=True)
    rc = subprocess.run(cmd, cwd=repo, env=scrubbed_env()).returncode
    if rc == PYTEST_NO_TESTS_COLLECTED and rc in ok_codes:
        print("[pre-push] pytest deselected all tests in target file(s) - ok.", flush=True)
    return rc in ok_codes


def main() -> int:
    if os.environ.get("BAKLOG_SKIP_PRE_PUSH_TESTS") == "1":
        print("[pre-push] BAKLOG_SKIP_PRE_PUSH_TESTS=1 - skipping related tests.")
        return 0
    repo = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    skip_notes: list[str] = []
    files = changed_files(repo, sys.stdin.read().splitlines(), skip_notes=skip_notes)
    for note in skip_notes:
        print(f"[pre-push] {note}")
    ruff, pytest_targets, vitest = plan(files, repo)
    feed_changed = bool(FEED_FILES.intersection(files))
    if not (ruff or pytest_targets or vitest or feed_changed):
        if not skip_notes:
            print("[pre-push] No code changes to test.")
        return 0

    ok = True
    py = _python(repo)
    if feed_changed:
        validator = repo / "shared" / "claims_feed_validate.py"
        if validator.is_file():
            cmd = [py, str(validator), "--root", str(repo)]
            try:
                _git(repo, "rev-parse", "--verify", "origin/main")
            except subprocess.CalledProcessError:
                print("[pre-push] cannot read origin/main baseline for free-claims feed", file=sys.stderr)
                ok = False
            else:
                cmd.extend(["--base-ref", "origin/main"])
                ok &= _run("free-claims feed validation", cmd, repo)
    if ruff:
        ok &= _run(f"ruff on {len(ruff)} file(s)", [py, "-m", "ruff", "check", *ruff], repo)
    if pytest_targets:
        ok &= _run(
            f"pytest on {len(pytest_targets)} file(s)",
            [py, "-m", "pytest", "-q", *pytest_targets],
            repo,
            ok_codes=(0, PYTEST_NO_TESTS_COLLECTED),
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
