"""scripts/hooks/pre_push_related_tests.py picks the right tests for a push."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "pre_push_related_tests", ROOT / "scripts" / "hooks" / "pre_push_related_tests.py"
)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)


@pytest.fixture(autouse=True)
def _no_hook_git_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Under a git hook GIT_DIR points at the real repo; temp-repo git calls must not inherit it.
    for key in list(os.environ):
        if key.upper().startswith("GIT_"):
            monkeypatch.delenv(key)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()


def _write(repo: Path, rel: str, text: str = "x\n") -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _init_repo(tmp_path: Path, branch: str = "main") -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", branch)
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _write(repo, "README.md")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    return repo


def test_plan_maps_modules_to_tests_and_js(tmp_path: Path) -> None:
    repo = tmp_path
    for rel in (
        "auth/secrets.py",
        "fetchers/fetch_ea.py",
        "tests/test_secrets.py",
        "tests/test_secrets_cross_process.py",
        "tests/test_fetch_ea.py",
        "tests/conftest.py",
        "js/table-bulk.js",
        "tests/missing-from-sync-clear.test.js",
        "docs/notes.md",
    ):
        _write(repo, rel)

    ruff, pytest_targets, vitest = hook.plan(
        [
            "auth/secrets.py",
            "fetchers/fetch_ea.py",
            "tests/conftest.py",
            "js/table-bulk.js",
            "tests/missing-from-sync-clear.test.js",
            "docs/notes.md",
            "deleted/gone.py",
        ],
        repo,
    )

    assert ruff == ["auth/secrets.py", "fetchers/fetch_ea.py", "tests/conftest.py"]
    assert pytest_targets == [
        "tests/test_fetch_ea.py",
        "tests/test_secrets.py",
        "tests/test_secrets_cross_process.py",
    ]
    assert vitest == ["js/table-bulk.js", "tests/missing-from-sync-clear.test.js"]


def test_changed_files_uses_remote_sha_and_skips_deletes(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    _write(repo, "js/a.js")
    _write(repo, "auth/b.py")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "change")
    head = _git(repo, "rev-parse", "HEAD")

    lines = [
        f"refs/heads/feat/x {head} refs/heads/feat/x {base}",
        f"(delete) {hook.ZERO_SHA} refs/heads/old {base}",
    ]
    assert hook.changed_files(repo, lines) == ["auth/b.py", "js/a.js"]


def test_deleted_and_renamed_files_run_remaining_related_tests(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    for rel in (
        "auth/gone.py",
        "auth/old_name.py",
        "js/removed.js",
        "js/widget.js",
        "tests/test_deleted.py",
    ):
        _write(repo, rel)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "add files")
    base = _git(repo, "rev-parse", "HEAD")

    (repo / "auth/gone.py").unlink()
    (repo / "js/removed.js").unlink()
    (repo / "js/widget.js").unlink()
    (repo / "tests/test_deleted.py").unlink()
    (repo / "auth/old_name.py").rename(repo / "auth/new_name.py")
    _write(repo, "tests/test_gone.py")
    _write(repo, "tests/test_old_name.py")
    _write(repo, "tests/test_new_name.py")
    _write(repo, "tests/test_consumer.py", "from auth import gone\n")
    _write(repo, "tests/removed.test.js")
    _write(repo, "tests/consumer.test.js", "import '../js/widget.js';\n")
    _write(repo, "tests/unrelated.test.js", "import '../js/other.js';\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "delete and rename")
    head = _git(repo, "rev-parse", "HEAD")

    files = hook.changed_files(repo, [f"refs/heads/main {head} refs/heads/main {base}"])
    assert {"auth/gone.py", "auth/old_name.py", "js/removed.js", "js/widget.js", "tests/test_deleted.py"} <= set(files)

    ruff, pytest_targets, vitest = hook.plan(files, repo)
    assert "auth/gone.py" not in ruff
    assert "tests/test_deleted.py" not in ruff
    assert "tests/test_deleted.py" not in pytest_targets
    assert {
        "tests/test_gone.py",
        "tests/test_old_name.py",
        "tests/test_new_name.py",
        "tests/test_consumer.py",
    } <= set(pytest_targets)
    assert "tests/removed.test.js" in vitest
    assert "tests/consumer.test.js" in vitest
    assert "js/removed.js" not in vitest

def test_deleted_js_does_not_select_unrelated_tests(tmp_path: Path) -> None:
    _write(tmp_path, "tests/removed.test.js")
    _write(tmp_path, "tests/unrelated.test.js", "import '../js/other.js';\n")
    assert hook.plan(["js/removed.js"], tmp_path) == ([], [], ["tests/removed.test.js"])


def test_pre_push_hook_is_executable_in_git() -> None:
    proc = subprocess.run(
        ["git", "ls-files", "-s", "scripts/hooks/pre-push"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.startswith("100755 "), proc.stdout


def test_changed_files_preserves_non_ascii_paths_via_nul_delimiter(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    base = _git(repo, "rev-parse", "HEAD")
    _write(repo, "js/caf\u00e9.js")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "non-ascii")
    head = _git(repo, "rev-parse", "HEAD")

    lines = [f"refs/heads/feat/x {head} refs/heads/feat/x {base}"]
    assert hook.changed_files(repo, lines) == ["js/caf\u00e9.js"]


def test_changed_files_skips_non_head_ref_and_unresolved_base(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, branch="topic")
    topic_head = _git(repo, "rev-parse", "HEAD")

    notes: list[str] = []
    # topic repo has neither origin/main nor main, and remote_sha is ZERO_SHA.
    assert (
        hook.changed_files(
            repo,
            [f"refs/heads/topic {topic_head} refs/heads/topic {hook.ZERO_SHA}"],
            skip_notes=notes,
        )
        == []
    )
    assert len(notes) == 1
    assert "Could not resolve base commit" in notes[0]

    # Push a ref whose sha does not match checked-out HEAD.
    _git(repo, "checkout", "-qb", "other")
    _write(repo, "js/other.js")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "other")
    notes.clear()
    assert (
        hook.changed_files(
            repo,
            [f"refs/heads/topic {topic_head} refs/heads/topic {hook.ZERO_SHA}"],
            skip_notes=notes,
        )
        == []
    )
    assert len(notes) == 1
    assert "not checked out at HEAD" in notes[0]


def test_run_accepts_pytest_exit_5_when_all_deselected(tmp_path: Path) -> None:
    assert hook._run(
        "pytest deselected simulation",
        [sys.executable, "-c", "raise SystemExit(5)"],
        tmp_path,
        ok_codes=(0, hook.PYTEST_NO_TESTS_COLLECTED),
    )
    assert not hook._run(
        "pytest real failure simulation",
        [sys.executable, "-c", "raise SystemExit(1)"],
        tmp_path,
        ok_codes=(0, hook.PYTEST_NO_TESTS_COLLECTED),
    )


def test_scrubbed_env_strips_git_hook_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_DIR", "/real/.git")
    monkeypatch.setenv("GIT_INDEX_FILE", "/real/.git/index")
    monkeypatch.setenv("BAKLOG_KEEP", "1")
    env = hook.scrubbed_env()
    assert "GIT_DIR" not in env
    assert "GIT_INDEX_FILE" not in env
    assert env["BAKLOG_KEEP"] == "1"


def test_changed_files_new_branch_diffs_against_main(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, "checkout", "-qb", "feat/y")
    _write(repo, "tests/test_y.py")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "y")
    head = _git(repo, "rev-parse", "HEAD")

    lines = [f"refs/heads/feat/y {head} refs/heads/feat/y {hook.ZERO_SHA}"]
    assert hook.changed_files(repo, lines) == ["tests/test_y.py"]
