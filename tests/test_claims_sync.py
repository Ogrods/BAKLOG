"""Admin "Save and sync": commit + push claims/ in the private clone."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from shared import claims_paths
from shared.claims_sync import (
    ClaimsSyncError,
    dispatch_claims_ingest,
    pull_claims_decisions,
    sync_claims_decisions,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture()
def internal_clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "steam-backlog"
    repo.mkdir()
    internal = tmp_path / "baklog-internal"
    _git(tmp_path, "clone", "-q", str(origin), str(internal))
    for key, val in (("user.email", "t@example.invalid"), ("user.name", "t")):
        _git(internal, "config", key, val)
    _git(internal, "checkout", "-q", "-b", "main")
    (internal / "claims").mkdir()
    (internal / "claims" / "free_claims.approved.json").write_text('{"ids": []}\n', encoding="utf-8")
    (internal / "notes.txt").write_text("private\n", encoding="utf-8")
    _git(internal, "add", ".")
    _git(internal, "commit", "-q", "-m", "seed")
    _git(internal, "push", "-q", "-u", "origin", "main")
    monkeypatch.delenv(claims_paths.INTERNAL_REPO_ENV, raising=False)
    return repo, internal, origin


def test_sync_commits_and_pushes_only_claims(internal_clone) -> None:
    repo, internal, origin = internal_clone
    (internal / "claims" / "free_claims.approved.json").write_text(
        '{"ids": ["epic-a"]}\n', encoding="utf-8"
    )
    (internal / "notes.txt").write_text("edited but not staged\n", encoding="utf-8")
    result = sync_claims_decisions(repo, message="claims: test")
    assert result["changed"] is True
    assert result["pushed"] is True
    assert result["sha"] == _git(origin, "rev-parse", "--short", "main")
    files = _git(origin, "show", "--name-only", "--format=", "main").splitlines()
    assert files == ["claims/free_claims.approved.json"]
    assert "notes.txt" in _git(internal, "status", "--short")


def test_sync_noop_when_unchanged(internal_clone) -> None:
    repo, _, origin = internal_clone
    before = _git(origin, "rev-parse", "--short", "main")
    result = sync_claims_decisions(repo)
    assert result["changed"] is False
    assert result["sha"] == before


def test_sync_rebases_over_remote_change(internal_clone, tmp_path: Path) -> None:
    repo, internal, origin = internal_clone
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(origin), str(other))
    for key, val in (("user.email", "ci@example.invalid"), ("user.name", "ci")):
        _git(other, "config", key, val)
    (other / "claims" / "auto_decisions.json").write_text('{"approve": []}\n', encoding="utf-8")
    _git(other, "add", ".")
    _git(other, "commit", "-q", "-m", "ci autopilot")
    _git(other, "push", "-q")
    (internal / "claims" / "free_claims.approved.json").write_text(
        '{"ids": ["epic-b"]}\n', encoding="utf-8"
    )
    result = sync_claims_decisions(repo)
    assert result["pushed"] is True
    log = _git(origin, "log", "--format=%s", "main").splitlines()
    assert log[:2] == ["claims: owner decisions from admin", "ci autopilot"]


def test_sync_missing_clone_raises(tmp_path: Path) -> None:
    with pytest.raises(ClaimsSyncError, match="not found"):
        sync_claims_decisions(tmp_path)


def test_sync_aborts_rebase_on_pull_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "baklog-internal" / "claims").mkdir(parents=True)
    repo = tmp_path / "steam-backlog"
    repo.mkdir()
    monkeypatch.delenv(claims_paths.INTERNAL_REPO_ENV, raising=False)
    calls: list[list[str]] = []

    def fake(cmd, **kwargs):
        calls.append(cmd[3:])
        args = cmd[3:]
        sub = args[0]
        if sub == "diff":
            return subprocess.CompletedProcess(cmd, 1, "", "")
        if sub == "rev-parse" and "@{upstream}" in args:
            return subprocess.CompletedProcess(cmd, 0, "origin/main\n", "")
        if sub == "rev-parse":
            return subprocess.CompletedProcess(cmd, 0, "main\n", "")
        if sub == "fetch":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub == "rebase" and "--abort" in args:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub == "rebase":
            return subprocess.CompletedProcess(cmd, 1, "", "CONFLICT (content)")
        return subprocess.CompletedProcess(cmd, 0, "abc123\n", "")

    with pytest.raises(ClaimsSyncError, match="CONFLICT"):
        sync_claims_decisions(repo, runner=fake)
    assert "pull" not in [c[0] for c in calls]
    assert calls[0][:3] == ["rev-parse", "--abbrev-ref", "HEAD"]
    assert calls[1][:3] == ["rev-parse", "--abbrev-ref", "@{upstream}"]
    assert calls[2] == ["fetch", "-q", "origin", "main"]
    assert calls[3] == ["rebase", "--autostash", "origin/main"]
    assert calls[-1] == ["rebase", "--abort"]


def test_pull_raises_when_rebase_ok_but_index_unmerged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Autostash can leave unmerged paths even when git rebase exits 0."""
    (tmp_path / "baklog-internal" / "claims").mkdir(parents=True)
    repo = tmp_path / "steam-backlog"
    repo.mkdir()
    monkeypatch.delenv(claims_paths.INTERNAL_REPO_ENV, raising=False)
    calls: list[list[str]] = []

    def fake(cmd, **kwargs):
        calls.append(cmd[3:])
        args = cmd[3:]
        sub = args[0]
        if sub == "rev-parse" and "@{upstream}" in args:
            return subprocess.CompletedProcess(cmd, 0, "origin/main\n", "")
        if sub == "rev-parse":
            return subprocess.CompletedProcess(cmd, 0, "main\n", "")
        if sub == "fetch":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub == "rebase":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if sub == "ls-files" and "--unmerged" in args:
            return subprocess.CompletedProcess(
                cmd,
                0,
                "100644 abcdef0 1\tclaims/free_claims.approved.json\n"
                "100644 abcdef1 2\tclaims/free_claims.approved.json\n",
                "",
            )
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with pytest.raises(ClaimsSyncError, match="unresolved merge conflicts"):
        pull_claims_decisions(repo, runner=fake)
    assert ["ls-files", "--unmerged"] in calls
    assert ["rebase", "--abort"] not in calls


def test_sync_survives_multi_ref_fetch_head(internal_clone, tmp_path: Path) -> None:
    """Bare multi-ref pull --rebase fails; sync still uses a single onto."""
    repo, internal, origin = internal_clone
    other = tmp_path / "other-work"
    _git(tmp_path, "clone", "-q", str(origin), str(other))
    for key, val in (("user.email", "ci@example.invalid"), ("user.name", "ci")):
        _git(other, "config", key, val)
    _git(other, "checkout", "-q", "-b", "other")
    (other / "claims" / "side.txt").write_text("side\n", encoding="utf-8")
    _git(other, "add", ".")
    _git(other, "commit", "-q", "-m", "other branch")
    _git(other, "push", "-q", "-u", "origin", "other")

    poisoned = subprocess.run(
        ["git", "-C", str(internal), "pull", "--rebase", "origin", "main", "other"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert poisoned.returncode != 0
    assert "Cannot rebase onto multiple branches" in (poisoned.stderr or "")

    _git(internal, "fetch", "origin", "main", "other")
    (internal / "claims" / "free_claims.approved.json").write_text(
        '{"ids": ["epic-multi"]}\n', encoding="utf-8"
    )
    result = sync_claims_decisions(repo)
    assert result["pushed"] is True
    assert result["changed"] is True
    files = _git(origin, "show", "--name-only", "--format=", "main").splitlines()
    assert files == ["claims/free_claims.approved.json"]


def _scrape(path: Path, fetched_at: str, ids: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"fetched_at": fetched_at, "items": [{"id": i} for i in ids]}) + "\n",
        encoding="utf-8",
    )


def test_resolve_scrape_path_picks_newer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(claims_paths.INTERNAL_REPO_ENV, raising=False)
    repo = tmp_path / "steam-backlog"
    local = repo / "curated" / "free_claims.auto.json"
    shared_scrape = tmp_path / "baklog-internal" / "claims" / "free_claims.auto.json"
    _scrape(local, "2026-10-13T07:00:00+00:00", ["a"])
    assert claims_paths.resolve_scrape_path(repo) == local
    _scrape(shared_scrape, "2026-10-13T13:00:00Z", ["a", "b"])
    assert claims_paths.resolve_scrape_path(repo) == shared_scrape
    _scrape(local, "2026-10-13T14:00:00+00:00", ["a"])
    assert claims_paths.resolve_scrape_path(repo) == local
    local.unlink()
    assert claims_paths.resolve_scrape_path(repo) == shared_scrape


def test_sync_shares_newer_local_scrape(internal_clone) -> None:
    repo, internal, origin = internal_clone
    _scrape(internal / "claims" / "free_claims.auto.json", "2026-10-13T07:00:00Z", ["a"])
    _git(internal, "add", ".")
    _git(internal, "commit", "-q", "-m", "ci scrape")
    _git(internal, "push", "-q")
    _scrape(repo / "curated" / "free_claims.auto.json", "2026-10-13T09:00:00Z", ["a", "b"])
    result = sync_claims_decisions(repo)
    assert result["changed"] is True
    files = _git(origin, "show", "--name-only", "--format=", "main").splitlines()
    assert files == ["claims/free_claims.auto.json"]
    _scrape(repo / "curated" / "free_claims.auto.json", "2026-10-13T06:00:00Z", ["old"])
    assert sync_claims_decisions(repo)["changed"] is False


def test_dispatch_targets_public_repo_explicitly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BAKLOG_PUBLIC_REPO", "o/BAKLOG")
    calls: list[list[str]] = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    result = dispatch_claims_ingest(runner=fake)
    assert calls == [["gh", "workflow", "run", "claims-ingest.yml", "-R", "o/BAKLOG"]]
    assert result == {
        "workflow": "claims-ingest.yml",
        "url": "https://github.com/o/BAKLOG/actions/workflows/claims-ingest.yml",
    }


def test_dispatch_defaults_to_public_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BAKLOG_PUBLIC_REPO", raising=False)
    calls: list[list[str]] = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    dispatch_claims_ingest(runner=fake)
    assert calls[0][-2:] == ["-R", "Ogrods/BAKLOG"]


def test_dispatch_reports_gh_failure() -> None:
    def fake(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, "", "HTTP 403: Resource not accessible")

    with pytest.raises(ClaimsSyncError, match="403"):
        dispatch_claims_ingest(runner=fake)


def test_dispatch_without_gh_cli() -> None:
    def fake(cmd, **kwargs):
        raise FileNotFoundError(cmd[0])

    with pytest.raises(ClaimsSyncError, match="gh"):
        dispatch_claims_ingest(runner=fake)
