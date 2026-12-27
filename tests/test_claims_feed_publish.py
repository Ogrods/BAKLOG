"""Admin Publish: commit local feed onto sticky refresh branch."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from shared.claims_feed_publish import FEED_FALLBACK, FEED_PATHS, FEED_WEB, STICKY_BRANCH, publish_public_feed
from shared.claims_sync import (
    FEED_PUSH_TIMEOUT_SEC,
    FEED_WORKTREE_TIMEOUT_SEC,
    GIT_TIMEOUT_SEC,
    ClaimsSyncError,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _feed(items: list[dict], generated_at: str = "2026-10-29T12:00:00+00:00") -> str:
    items = [{"store": "steam", **item} for item in items]
    return json.dumps({"generated_at": generated_at, "items": items}, indent=2) + "\n"


def _write_feed(repo: Path, items: list[dict], generated_at: str = "2026-10-29T12:00:00+00:00") -> None:
    for rel in (FEED_WEB, FEED_FALLBACK):
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_feed(items, generated_at), encoding="utf-8")


@pytest.fixture()
def public_clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "steam-backlog"
    _git(tmp_path, "clone", "-q", str(origin), str(repo))
    for key, val in (("user.email", "t@example.invalid"), ("user.name", "t")):
        _git(repo, "config", key, val)
    _git(repo, "checkout", "-q", "-b", "main")
    # Minimal scripts so fingerprint + verify-added can run when present; tests
    # also exercise the no-scripts fallback by deleting them in some cases.
    scripts = repo / "scripts"
    scripts.mkdir()
    (scripts / "claims_feed_fingerprint.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "import json\n"
        "bef=json.loads(Path(sys.argv[sys.argv.index('--before')+1]).read_text(encoding='utf-8'))\n"
        "aft=json.loads(Path(sys.argv[sys.argv.index('--after')+1]).read_text(encoding='utf-8'))\n"
        "bi={str(i.get('id')):i for i in (bef.get('items') or [])}\n"
        "ai={str(i.get('id')):i for i in (aft.get('items') or [])}\n"
        "changed=bi!=ai\n"
        "raise SystemExit(0 if changed else 3)\n",
        encoding="utf-8",
    )
    _write_feed(repo, [{"id": "a", "title": "A", "claim_url": "https://example.com/a"}])
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "seed feed")
    _git(repo, "push", "-q", "-u", "origin", "main")
    monkeypatch.setenv("BAKLOG_PUBLIC_REPO", "o/BAKLOG")
    return repo, origin


def _gh_recorder(
    calls: list[list[str]],
    *,
    pr_number: str = "42",
    merge_auto_fail: bool = False,
):
    def runner(cmd, **kwargs):
        if cmd and cmd[0] == "gh":
            calls.append(cmd)
            sub = cmd[1:3]
            out = ""
            if sub == ["pr", "list"] and "number,autoMergeRequest" in cmd:
                out = "[]"
            elif sub == ["pr", "list"]:
                # --jq selects; emulate empty then object after create.
                jq = ""
                if "--jq" in cmd:
                    jq = cmd[cmd.index("--jq") + 1]
                created = any(c[1:3] == ["pr", "create"] for c in calls[:-1])
                if "number,url" in cmd or "number,url" in " ".join(cmd):
                    if created or any(c[1:3] == ["pr", "edit"] for c in calls):
                        out = json.dumps(
                            {
                                "number": int(pr_number),
                                "url": f"https://github.com/o/BAKLOG/pull/{pr_number}",
                            }
                        )
                    else:
                        out = ""
                elif "number // empty" in jq or jq.endswith("number // empty"):
                    out = pr_number if created else ""
                else:
                    out = ""
            elif sub == ["pr", "create"]:
                out = f"https://github.com/o/BAKLOG/pull/{pr_number}\n"
            elif sub == ["pr", "view"]:
                out = "false\n"
            elif sub == ["pr", "merge"] and "--auto" in cmd and merge_auto_fail:
                return subprocess.CompletedProcess(
                    cmd, 1, "", "GraphQL: Pull request is in a non-mergeable state"
                )
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return subprocess.run(cmd, **kwargs)

    return runner


def test_publish_pushes_sticky_branch_and_opens_pr(public_clone) -> None:
    repo, origin = public_clone
    _write_feed(
        repo,
        [
            {"id": "a", "title": "A", "claim_url": "https://example.com/a"},
            {"id": "b", "title": "B", "claim_url": "https://example.com/b"},
        ],
        generated_at="2026-10-29T13:00:00+00:00",
    )
    calls: list[list[str]] = []
    result = publish_public_feed(repo, runner=_gh_recorder(calls))
    assert result["changed"] is True
    assert result["pushed"] is True
    assert result["pr_url"].endswith("/pull/42")
    assert result["url"] == result["pr_url"]
    # Sticky tip on origin has both feed files.
    files = _git(origin, "ls-tree", "-r", "--name-only", STICKY_BRANCH).splitlines()
    assert FEED_WEB.as_posix() in files
    assert FEED_FALLBACK.as_posix() in files
    assert any(c[1:3] == ["pr", "create"] for c in calls)
    # Worktree cleaned up - no leftover sticky checkout in repo.
    assert STICKY_BRANCH not in _git(repo, "branch", "--list", STICKY_BRANCH)


def test_publish_noop_when_fingerprint_unchanged(public_clone) -> None:
    repo, _origin = public_clone
    # Same items, newer stamp only - stub fingerprint treats dict inequality;
    # rewrite identical bytes so bi==ai.
    items = [{"id": "a", "title": "A", "claim_url": "https://example.com/a"}]
    _write_feed(repo, items, generated_at="2026-10-29T12:00:00+00:00")
    calls: list[list[str]] = []
    result = publish_public_feed(repo, runner=_gh_recorder(calls))
    assert result["changed"] is False
    assert result["pushed"] is False
    assert result["pr_url"] is None
    # Stale close attempted (list then maybe close) - at least a pr list happened.
    assert any(c[1:3] == ["pr", "list"] for c in calls)
    assert not any(c[1:3] == ["pr", "create"] for c in calls)


def test_publish_missing_local_feed_raises(tmp_path: Path) -> None:
    with pytest.raises(ClaimsSyncError, match="missing local feed"):
        publish_public_feed(tmp_path, push=False)


def test_publish_without_gh_cli(public_clone) -> None:
    repo, _ = public_clone
    _write_feed(
        repo,
        [{"id": "z", "title": "Z", "claim_url": "https://example.com/z"}],
        generated_at="2026-10-29T14:00:00+00:00",
    )

    def runner(cmd, **kwargs):
        if cmd and cmd[0] == "gh":
            raise FileNotFoundError("gh")
        return subprocess.run(cmd, **kwargs)

    with pytest.raises(ClaimsSyncError, match="gh"):
        publish_public_feed(repo, runner=runner)


def test_publish_soft_fails_auto_merge_after_push(public_clone) -> None:
    """Sticky push + PR create succeed even when gh pr merge --auto fails."""
    repo, origin = public_clone
    # Same ids, changed claim_url → fingerprint change, no new ids → auto_merge True.
    _write_feed(
        repo,
        [{"id": "a", "title": "A", "claim_url": "https://example.com/a-new"}],
        generated_at="2026-10-30T12:00:00+00:00",
    )
    calls: list[list[str]] = []
    result = publish_public_feed(
        repo, runner=_gh_recorder(calls, merge_auto_fail=True)
    )
    assert result["changed"] is True
    assert result["pushed"] is True
    assert result["pr_url"].endswith("/pull/42")
    assert result["auto_merge"] is False
    assert result.get("warning") and "merge --auto" in result["warning"]
    assert any(c[1:3] == ["pr", "merge"] and "--auto" in c for c in calls)
    files = _git(origin, "ls-tree", "-r", "--name-only", STICKY_BRANCH).splitlines()
    assert FEED_WEB.as_posix() in files


def _change_feed(repo: Path) -> str:
    _write_feed(repo, [{"id": "z", "title": "Z", "claim_url": "https://example.com/z"}])
    return (repo / FEED_WEB).read_text(encoding="utf-8")


def _git_args(cmd) -> list[str]:
    if cmd and cmd[0] == "git" and len(cmd) > 3 and cmd[1] == "-C":
        return list(cmd[3:])
    return []


def test_publish_uses_separate_timeouts_and_keeps_push_hooks(public_clone, monkeypatch) -> None:
    repo, _origin = public_clone
    _change_feed(repo)
    monkeypatch.delenv("BAKLOG_SKIP_INTERNAL_SYNC", raising=False)
    monkeypatch.delenv("BAKLOG_SKIP_PRE_PUSH_TESTS", raising=False)
    base = _gh_recorder([])
    seen: list[tuple[list[str], dict]] = []

    def runner(cmd, **kwargs):
        args = _git_args(cmd)
        if args:
            seen.append((args, kwargs))
        return base(cmd, **kwargs)

    result = publish_public_feed(repo, runner=runner)
    assert result["pushed"] is True
    assert FEED_PUSH_TIMEOUT_SEC > GIT_TIMEOUT_SEC
    assert FEED_WORKTREE_TIMEOUT_SEC > GIT_TIMEOUT_SEC

    pushes = [(args, kw) for args, kw in seen if args[0] == "push"]
    assert len(pushes) == 1
    args, kw = pushes[0]
    assert kw["timeout"] == FEED_PUSH_TIMEOUT_SEC
    assert "--no-verify" not in args and "-n" not in args
    assert kw["env"]["BAKLOG_SKIP_INTERNAL_SYNC"] == "1"
    assert "BAKLOG_SKIP_PRE_PUSH_TESTS" not in kw["env"]
    assert "BAKLOG_SKIP_INTERNAL_SYNC" not in os.environ

    worktree_calls = [
        kw for args, kw in seen if args[0] == "worktree" or args[:2] == ["branch", "-D"]
    ]
    assert len(worktree_calls) == 3
    assert all(kw["timeout"] == FEED_WORKTREE_TIMEOUT_SEC for kw in worktree_calls)
    for args, other in seen:
        if args[0] != "push":
            assert "BAKLOG_SKIP_INTERNAL_SYNC" not in (other.get("env") or {})
        if args[0] in ("fetch", "add", "commit"):
            assert other["timeout"] == GIT_TIMEOUT_SEC


@pytest.mark.parametrize("existing_pr", [False, True])
def test_push_timeout_continues_when_remote_has_exact_commit(public_clone, existing_pr) -> None:
    repo, origin = public_clone
    saved = _change_feed(repo)
    calls: list[list[str]] = []
    base = _gh_recorder(calls)
    local_heads: list[str] = []

    def runner(cmd, **kwargs):
        args = _git_args(cmd)
        if args[:1] == ["push"]:
            local_heads.append(_git(Path(cmd[2]), "rev-parse", "HEAD"))
            base(cmd, **kwargs)
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        if existing_pr and cmd[:3] == ["gh", "pr", "list"]:
            calls.append(cmd)
            out = json.dumps({"number": 42, "url": "https://github.com/o/BAKLOG/pull/42"})
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return base(cmd, **kwargs)

    result = publish_public_feed(repo, runner=runner)
    assert result["pushed"] is True
    assert result["pr_url"].endswith("/pull/42")
    assert _git(origin, "rev-parse", STICKY_BRANCH) == local_heads[0]
    assert (repo / FEED_WEB).read_text(encoding="utf-8") == saved
    action = ["pr", "edit"] if existing_pr else ["pr", "create"]
    assert any(c[1:3] == action for c in calls)
    assert len(_git(repo, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize(
    "remote_state",
    ["missing", "different", "different_ref", "lookup_error", "lookup_timeout", "lookup_oserror"],
)
def test_push_timeout_raises_when_remote_commit_unconfirmed(public_clone, remote_state) -> None:
    repo, origin = public_clone
    saved = _change_feed(repo)
    if remote_state == "different":
        _git(origin, "update-ref", f"refs/heads/{STICKY_BRANCH}", "refs/heads/main")
    calls: list[list[str]] = []
    base = _gh_recorder(calls)
    worktrees: list[Path] = []

    def runner(cmd, **kwargs):
        args = _git_args(cmd)
        if args[:1] == ["push"]:
            worktrees.append(Path(cmd[2]))
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        if args[:1] == ["ls-remote"]:
            if remote_state == "lookup_error":
                return subprocess.CompletedProcess(cmd, 128, "", "remote unavailable")
            if remote_state == "lookup_timeout":
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            if remote_state == "lookup_oserror":
                raise OSError("git unavailable")
            if remote_state == "different_ref":
                local = _git(Path(cmd[2]), "rev-parse", "HEAD")
                out = f"{local}\trefs/other/refs/heads/{STICKY_BRANCH}\n"
                return subprocess.CompletedProcess(cmd, 0, out, "")
        return base(cmd, **kwargs)

    with pytest.raises(ClaimsSyncError) as exc:
        publish_public_feed(repo, runner=runner)
    message = str(exc.value)
    assert "timed out" in message
    assert "saved locally" in message
    assert "retry Publish" in message
    assert isinstance(exc.value.__cause__, subprocess.TimeoutExpired)
    assert not any(c[1:3] in (["pr", "create"], ["pr", "edit"]) for c in calls)
    assert (repo / FEED_WEB).read_text(encoding="utf-8") == saved
    assert (repo / FEED_FALLBACK).read_text(encoding="utf-8") == saved
    assert not worktrees[0].parent.exists()
    assert len(_git(repo, "worktree", "list").splitlines()) == 1


def test_rejected_push_does_not_open_pr(public_clone) -> None:
    repo, _origin = public_clone
    _change_feed(repo)
    calls: list[list[str]] = []
    base = _gh_recorder(calls)
    lookups: list[list[str]] = []

    def runner(cmd, **kwargs):
        args = _git_args(cmd)
        if args[:1] == ["push"]:
            return subprocess.CompletedProcess(cmd, 1, "", "pre-push leak check failed")
        if args[:1] == ["ls-remote"]:
            lookups.append(cmd)
        return base(cmd, **kwargs)

    with pytest.raises(ClaimsSyncError, match="pre-push leak check failed"):
        publish_public_feed(repo, runner=runner)
    assert not lookups
    assert not any(c[1:3] == ["pr", "create"] for c in calls)


@pytest.mark.parametrize("push_fails", [True, False])
@pytest.mark.parametrize("remove_outcome", ["timeout", "error"])
def test_cleanup_timeouts_preserve_publish_outcome(public_clone, caplog, push_fails, remove_outcome) -> None:
    repo, _origin = public_clone
    _change_feed(repo)
    base = _gh_recorder([])
    cleanup_calls: list[list[str]] = []
    worktrees: list[Path] = []

    def runner(cmd, **kwargs):
        args = _git_args(cmd)
        if args[:1] == ["push"] and push_fails:
            return subprocess.CompletedProcess(cmd, 1, "", "original push failure")
        if args[:2] == ["worktree", "add"]:
            worktrees.append(Path(args[3]))
        if args[:2] in (["worktree", "remove"], ["worktree", "prune"]) or args[:2] == ["branch", "-D"]:
            cleanup_calls.append(args)
            if args[:2] == ["worktree", "remove"] and remove_outcome == "error":
                return subprocess.CompletedProcess(cmd, 1, "", "remove failed")
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return base(cmd, **kwargs)

    if push_fails:
        with pytest.raises(ClaimsSyncError, match="original push failure"):
            publish_public_feed(repo, runner=runner)
    else:
        result = publish_public_feed(repo, runner=runner)
        assert result["pushed"] is True
        assert result["pr_url"].endswith("/pull/42")

    assert [args[:2] for args in cleanup_calls] == [
        ["worktree", "remove"],
        ["worktree", "prune"],
        ["branch", "-D"],
    ]
    assert not worktrees[0].parent.exists()
    assert "Feed worktree cleanup" in caplog.text


@pytest.mark.parametrize("push_fails", [True, False])
def test_publish_same_size_feed_with_matching_timestamp_seconds(public_clone, push_fails) -> None:
    repo, origin = public_clone
    _change_feed(repo)
    expected = {rel: (repo / rel).read_bytes() for rel in FEED_PATHS}
    calls: list[list[str]] = []
    base = _gh_recorder(calls)

    def runner(cmd, **kwargs):
        args = _git_args(cmd)
        if args[:2] == ["checkout", "-B"]:
            worktree = Path(cmd[2])
            for rel in FEED_PATHS:
                # Same byte length and whole-second mtime as the checked-out file.
                checked_out = (worktree / rel).stat()
                assert (repo / rel).stat().st_size == checked_out.st_size
                ns = (checked_out.st_mtime_ns // 1_000_000_000) * 1_000_000_000
                os.utime(repo / rel, ns=(ns, ns))
            # Write the index in a later second so Git trusts its cached stat data.
            time.sleep(1.05)
        if args[:1] == ["push"] and push_fails:
            return subprocess.CompletedProcess(cmd, 1, "", "original push failure")
        return base(cmd, **kwargs)

    if push_fails:
        with pytest.raises(ClaimsSyncError, match="original push failure"):
            publish_public_feed(repo, runner=runner)
        assert not _git(origin, "branch", "--list", STICKY_BRANCH)
        assert not any(c[1:3] in (["pr", "create"], ["pr", "edit"]) for c in calls)
    else:
        result = publish_public_feed(repo, runner=runner)
        assert result["changed"] is True
        assert result["pushed"] is True
        for rel in FEED_PATHS:
            published = _git(origin, "show", f"{STICKY_BRANCH}:{rel.as_posix()}")
            assert json.loads(published) == json.loads(expected[rel])

    for rel in FEED_PATHS:
        assert (repo / rel).read_bytes() == expected[rel]

@pytest.mark.parametrize("problem", ["regression", "mismatch", "missing-baseline", "audit"])
def test_publish_rejects_invalid_feed_before_push(public_clone, problem):
    repo, origin = public_clone
    original = {"id": "a", "title": "A", "claim_url": "https://example.com/a",
                "first_seen": "2026-10-01T00:00:00Z"}
    _write_feed(repo, [original])
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "baseline")
    _git(repo, "push", "-q", "origin", "main")

    candidate = dict(original, title="Changed")
    if problem == "regression":
        candidate["first_seen"] = "2026-10-20T00:00:00Z"
    _write_feed(repo, [candidate])
    if problem == "mismatch":
        (repo / FEED_FALLBACK).write_text(_feed([]), encoding="utf-8")
    if problem == "missing-baseline":
        _git(repo, "rm", "-q", "-f", FEED_WEB.as_posix())
        _git(repo, "commit", "-q", "-m", "remove baseline")
        _git(repo, "push", "-q", "origin", "main")
        _write_feed(repo, [candidate])
    if problem == "audit":
        (repo / "scripts" / "audit_free_surface_data.py").write_text(
            "raise SystemExit('high severity finding')\n", encoding="utf-8"
        )

    calls = []
    base = _gh_recorder(calls)

    def runner(cmd, **kwargs):
        if cmd[:3] == ["gh", "pr", "list"]:
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "42\n", "")
        return base(cmd, **kwargs)

    with pytest.raises(ClaimsSyncError):
        publish_public_feed(repo, runner=runner)
    assert not _git(origin, "branch", "--list", STICKY_BRANCH)
    assert not any(c[1:3] in (["pr", "create"], ["pr", "close"]) for c in calls)
    assert any("--disable-auto" in c for c in calls)


def test_unexplained_title_change_requires_manual_merge(public_clone):
    repo, _ = public_clone
    _write_feed(repo, [{"id": "a", "title": "Renamed", "claim_url": "https://example.com/a"}])
    calls = []
    result = publish_public_feed(repo, runner=_gh_recorder(calls))
    assert result["pushed"] is True
    assert result["auto_merge"] is False
    assert not any(c[1:3] == ["pr", "merge"] and "--auto" in c for c in calls)


@pytest.mark.parametrize("failure", [None, "list", "disable"])
def test_title_change_disables_existing_automerge_before_push(public_clone, failure):
    repo, origin = public_clone
    _write_feed(repo, [{"id": "a", "title": "Renamed", "claim_url": "https://example.com/a"}])
    calls = []
    base = _gh_recorder(calls)
    state = {"enabled": True}

    def runner(cmd, **kwargs):
        if cmd[:3] == ["gh", "pr", "list"] and "number,autoMergeRequest" in cmd:
            calls.append(cmd)
            if failure == "list":
                return subprocess.CompletedProcess(cmd, 1, "", "list failed")
            rows = [{
                "number": 42,
                "autoMergeRequest": {"mergeMethod": "SQUASH"} if state["enabled"] else None,
            }]
            return subprocess.CompletedProcess(cmd, 0, json.dumps(rows), "")
        if cmd[:3] == ["gh", "pr", "merge"] and "--disable-auto" in cmd:
            calls.append(cmd)
            if failure == "disable":
                return subprocess.CompletedProcess(cmd, 1, "", "disable failed")
            state["enabled"] = False
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[0] == "git" and "push" in cmd:
            assert state["enabled"] is False
        return base(cmd, **kwargs)

    if failure:
        with pytest.raises(ClaimsSyncError, match="refusing to push"):
            publish_public_feed(repo, runner=runner)
        assert not _git(origin, "branch", "--list", STICKY_BRANCH)
    else:
        result = publish_public_feed(repo, runner=runner)
        assert result["pushed"] is True
        assert result["auto_merge"] is False
