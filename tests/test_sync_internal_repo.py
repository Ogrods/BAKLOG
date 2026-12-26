"""Public pre-push must never commit baklog-internal into Ogrods/BAKLOG."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SYNC_PS1 = ROOT / "scripts" / "sync-internal-repo.ps1"
HOOK_PS1 = ROOT / "scripts" / "hooks" / "pre-push-internal.ps1"


def test_sync_script_clears_hook_git_env_and_merge_copies():
    text = SYNC_PS1.read_text(encoding="utf-8")
    assert "function Clear-InheritedGitEnv" in text
    assert "GIT_DIR" in text
    assert "GIT_INDEX_FILE" in text
    assert "git -C $Path" in text or "git -C $InternalRepo" in text
    assert "Remove-Item $dest -Recurse" not in text
    assert "baklog-internal" in text
    assert "Ogrods/BAKLOG" in text
    assert "reset" in text and "--hard" in text
    hook = HOOK_PS1.read_text(encoding="utf-8")
    assert "BAKLOG_SKIP_INTERNAL_SYNC" in hook
    assert "GIT_DIR" in hook


def _git(cwd: Path, *args: str, extra_env: dict[str, str] | None = None) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_AUTHOR_NAME": "baklog-test",
            "GIT_AUTHOR_EMAIL": "baklog-test@example.com",
            "GIT_COMMITTER_NAME": "baklog-test",
            "GIT_COMMITTER_EMAIL": "baklog-test@example.com",
        }
    )
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, f"git {args} failed: {proc.stdout}\n{proc.stderr}"
    return (proc.stdout or "").strip()


def _init_repo(path: Path, *, origin: str) -> None:
    path.mkdir(parents=True)
    subprocess.run(
        ["git", "init"],
        check=True,
        capture_output=True,
        text=True,
        cwd=path,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    )
    _git(path, "config", "user.email", "baklog-test@example.com")
    _git(path, "config", "user.name", "baklog-test")
    _git(path, "checkout", "-B", "main")
    _git(path, "remote", "add", "origin", origin)


def _run_sync(
    *,
    repo_root: Path,
    internal: Path,
    manifest: Path,
    push: bool = False,
    message: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    if extra_env:
        env.update(extra_env)
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(SYNC_PS1),
        "-RepoRoot",
        str(repo_root),
        "-InternalRepo",
        str(internal),
        "-ManifestFile",
        str(manifest),
    ]
    if push:
        cmd.append("-Push")
    if message is not None:
        cmd.extend(["-Message", message])
    return subprocess.run(
        cmd,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell sync script")
def test_sync_with_hook_git_dir_does_not_move_public_head(tmp_path: Path) -> None:
    public = tmp_path / "public"
    internal = tmp_path / "internal"
    _init_repo(public, origin="https://github.com/Ogrods/BAKLOG.git")
    _init_repo(internal, origin="https://github.com/Ogrods/baklog-internal.git")

    pub_rules = public / ".cursor" / "rules"
    pub_rules.mkdir(parents=True)
    (pub_rules / "landing.mdc").write_text("public-landing-rule\n", encoding="utf-8")
    (public / "keep-public.txt").write_text("public\n", encoding="utf-8")
    _git(public, "add", "-A")
    _git(public, "commit", "-m", "public base")
    public_head = _git(public, "rev-parse", "HEAD")

    int_rules = internal / ".cursor" / "rules"
    int_rules.mkdir(parents=True)
    (int_rules / "internal-workflow.mdc").write_text("keep-me\n", encoding="utf-8")
    (internal / "README.md").write_text("internal\n", encoding="utf-8")
    _git(internal, "add", "-A")
    _git(internal, "commit", "-m", "internal base")
    internal_head = _git(internal, "rev-parse", "HEAD")

    manifest = tmp_path / "manifest.txt"
    manifest.write_text(".cursor/rules/\n", encoding="utf-8")

    proc = _run_sync(
        repo_root=public,
        internal=internal,
        manifest=manifest,
        extra_env={"GIT_DIR": str(public / ".git")},
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"

    assert _git(public, "rev-parse", "HEAD") == public_head
    assert _git(internal, "rev-parse", "HEAD") != internal_head
    assert (internal / ".cursor" / "rules" / "landing.mdc").read_text(
        encoding="utf-8"
    ) == "public-landing-rule\n"
    assert (internal / ".cursor" / "rules" / "internal-workflow.mdc").read_text(
        encoding="utf-8"
    ) == "keep-me\n"
    assert (public / "keep-public.txt").read_text(encoding="utf-8") == "public\n"


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell sync script")
def test_sync_refuses_public_baklog_as_destination(tmp_path: Path) -> None:
    public = tmp_path / "public"
    _init_repo(public, origin="https://github.com/Ogrods/BAKLOG.git")
    (public / "README.md").write_text("public\n", encoding="utf-8")
    _git(public, "add", "-A")
    _git(public, "commit", "-m", "public base")
    public_head = _git(public, "rev-parse", "HEAD")

    manifest = tmp_path / "manifest.txt"
    manifest.write_text("README.md\n", encoding="utf-8")

    proc = _run_sync(repo_root=public, internal=public, manifest=manifest)
    assert proc.returncode != 0
    blob = f"{proc.stdout}\n{proc.stderr}"
    assert "same git work tree" in blob or "not baklog-internal" in blob
    assert _git(public, "rev-parse", "HEAD") == public_head


def _init_bare_remote(path: Path) -> None:
    path.mkdir(parents=True)
    subprocess.run(
        ["git", "init", "--bare"],
        check=True,
        capture_output=True,
        text=True,
        cwd=path,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    )


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell sync script")
def test_sync_stages_internal_only_tracker_and_leaves_non_manifest_untouched(
    tmp_path: Path,
) -> None:
    public = tmp_path / "public"
    internal = tmp_path / "internal"
    _init_repo(public, origin="https://github.com/Ogrods/BAKLOG.git")
    _init_repo(internal, origin="https://github.com/Ogrods/baklog-internal.git")

    (public / "keep.txt").write_text("public\n", encoding="utf-8")
    _git(public, "add", "-A")
    _git(public, "commit", "-m", "public base")

    (internal / "README.md").write_text("internal\n", encoding="utf-8")
    (internal / "tracker.html").write_text("line1\n", encoding="utf-8")
    claims_dir = internal / "claims"
    claims_dir.mkdir(parents=True)
    (claims_dir / "free_claims.approved.json").write_text("{}\n", encoding="utf-8")
    _git(internal, "add", "-A")
    _git(internal, "commit", "-m", "internal base")

    # Direct edit in internal-only tracker.html + unrelated dirty claims file.
    (internal / "tracker.html").write_text("line1\nline2-direct\n", encoding="utf-8")
    (claims_dir / "free_claims.approved.json").write_text('{"x": 1}\n', encoding="utf-8")

    manifest = tmp_path / "manifest.txt"
    manifest.write_text("tracker.html\n", encoding="utf-8")

    proc = _run_sync(
        repo_root=public,
        internal=internal,
        manifest=manifest,
        message="tracker: direct edit",
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert _git(internal, "status", "--porcelain", "--", "tracker.html") == ""
    assert "tracker: direct edit" in _git(internal, "log", "-1", "--pretty=%s")
    assert "claims/free_claims.approved.json" in _git(internal, "status", "--porcelain")


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell sync script")
def test_sync_skips_empty_manifest_noise_commit_when_unchanged(tmp_path: Path) -> None:
    public = tmp_path / "public"
    internal = tmp_path / "internal"
    _init_repo(public, origin="https://github.com/Ogrods/BAKLOG.git")
    _init_repo(internal, origin="https://github.com/Ogrods/baklog-internal.git")

    (public / "favicon.svg").write_text("<svg/>\n", encoding="utf-8")
    _git(public, "add", "-A")
    _git(public, "commit", "-m", "public base")

    (internal / "README.md").write_text("internal\n", encoding="utf-8")
    _git(internal, "add", "-A")
    _git(internal, "commit", "-m", "internal base")

    manifest = tmp_path / "manifest.txt"
    manifest.write_text("favicon.svg\n", encoding="utf-8")

    first = _run_sync(repo_root=public, internal=internal, manifest=manifest)
    assert first.returncode == 0, f"stdout={first.stdout}\nstderr={first.stderr}"
    head_after_first = _git(internal, "rev-parse", "HEAD")

    # Second run with identical content must not create a SYNC-MANIFEST-only commit.
    second = _run_sync(repo_root=public, internal=internal, manifest=manifest)
    assert second.returncode == 0, f"stdout={second.stdout}\nstderr={second.stderr}"
    assert _git(internal, "rev-parse", "HEAD") == head_after_first
    assert _git(internal, "status", "--porcelain") == ""


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell sync script")
def test_sync_push_rebases_onto_advanced_remote_and_resolves_manifest_conflict(
    tmp_path: Path,
) -> None:
    remote = tmp_path / "baklog-internal-remote.git"
    _init_bare_remote(remote)

    public_a = tmp_path / "public_a"
    public_b = tmp_path / "public_b"
    _init_repo(public_a, origin="https://github.com/Ogrods/BAKLOG.git")
    _init_repo(public_b, origin="https://github.com/Ogrods/BAKLOG.git")
    for pub in (public_a, public_b):
        (pub / "favicon.svg").write_text("<svg/>\n", encoding="utf-8")
        _git(pub, "add", "-A")
        _git(pub, "commit", "-m", "public base")

    internal_a = tmp_path / "internal_a"
    _init_repo(internal_a, origin=str(remote))
    (internal_a / "README.md").write_text("internal\n", encoding="utf-8")
    (internal_a / "tracker.html").write_text(
        "top\nmiddle-1\nmiddle-2\nmiddle-3\nmiddle-4\nbottom\n", encoding="utf-8"
    )
    (internal_a / "claims").mkdir()
    (internal_a / "claims" / "free_claims.approved.json").write_text("{}\n", encoding="utf-8")
    _git(internal_a, "add", "-A")
    _git(internal_a, "commit", "-m", "seed")
    _git(internal_a, "push", "-u", "origin", "main")
    # Extra remote branch so multi-ref fetches populate FETCH_HEAD with >1 ref.
    _git(internal_a, "push", "origin", "HEAD:refs/heads/chore/other-branch")

    manifest = tmp_path / "manifest.txt"
    manifest.write_text("favicon.svg\ntracker.html\n", encoding="utf-8")

    # Clone B starts from the initial seed before Clone A pushes a new sync commit.
    internal_b = tmp_path / "internal_b"
    subprocess.run(
        ["git", "clone", "-b", "main", str(remote), str(internal_b)],
        check=True,
        capture_output=True,
        text=True,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    )
    _git(internal_b, "config", "user.email", "baklog-test@example.com")
    _git(internal_b, "config", "user.name", "baklog-test")

    # Clone A edits top of tracker.html and pushes via sync-internal-repo.ps1 -Push.
    (internal_a / "tracker.html").write_text(
        "top-from-a\nmiddle-1\nmiddle-2\nmiddle-3\nmiddle-4\nbottom\n",
        encoding="utf-8",
    )
    proc_a = _run_sync(
        repo_root=public_a,
        internal=internal_a,
        manifest=manifest,
        push=True,
        message="tracker: from a",
    )
    assert proc_a.returncode == 0, f"stdout={proc_a.stdout}\nstderr={proc_a.stderr}"

    # Clone B (now behind origin/main!) edits bottom of tracker.html + has dirty claims.
    (internal_b / "tracker.html").write_text(
        "top\nmiddle-1\nmiddle-2\nmiddle-3\nmiddle-4\nbottom-from-b\n",
        encoding="utf-8",
    )
    (internal_b / "claims" / "free_claims.approved.json").write_text(
        '{"draft": true}\n', encoding="utf-8"
    )
    # Poison FETCH_HEAD in Clone B with multiple refs before running sync -Push.
    _git(internal_b, "fetch", "origin")

    proc_b = _run_sync(
        repo_root=public_b,
        internal=internal_b,
        manifest=manifest,
        push=True,
        message="tracker: from b",
    )
    assert proc_b.returncode == 0, f"stdout={proc_b.stdout}\nstderr={proc_b.stderr}"

    merged_tracker = (internal_b / "tracker.html").read_text(encoding="utf-8")
    assert "top-from-a" in merged_tracker
    assert "bottom-from-b" in merged_tracker
    assert (internal_b / "claims" / "free_claims.approved.json").read_text(
        encoding="utf-8"
    ) == '{"draft": true}\n'
    assert _git(internal_b, "rev-parse", "HEAD") == _git(
        remote, "rev-parse", "refs/heads/main"
    )


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell sync script")
def test_sync_push_aborts_rebase_cleanly_on_real_tracker_conflict(
    tmp_path: Path,
) -> None:
    remote = tmp_path / "baklog-internal-remote.git"
    _init_bare_remote(remote)

    public = tmp_path / "public"
    _init_repo(public, origin="https://github.com/Ogrods/BAKLOG.git")
    (public / "keep.txt").write_text("public\n", encoding="utf-8")
    _git(public, "add", "-A")
    _git(public, "commit", "-m", "public base")

    internal_a = tmp_path / "internal_a"
    _init_repo(internal_a, origin=str(remote))
    (internal_a / "README.md").write_text("internal\n", encoding="utf-8")
    (internal_a / "tracker.html").write_text("shared-line\n", encoding="utf-8")
    _git(internal_a, "add", "-A")
    _git(internal_a, "commit", "-m", "seed")
    _git(internal_a, "push", "-u", "origin", "main")

    internal_b = tmp_path / "internal_b"
    subprocess.run(
        ["git", "clone", "-b", "main", str(remote), str(internal_b)],
        check=True,
        capture_output=True,
        text=True,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    )
    _git(internal_b, "config", "user.email", "baklog-test@example.com")
    _git(internal_b, "config", "user.name", "baklog-test")

    manifest = tmp_path / "manifest.txt"
    manifest.write_text("tracker.html\n", encoding="utf-8")

    (internal_a / "tracker.html").write_text("conflict-a\n", encoding="utf-8")
    assert _run_sync(
        repo_root=public, internal=internal_a, manifest=manifest, push=True
    ).returncode == 0

    (internal_b / "tracker.html").write_text("conflict-b\n", encoding="utf-8")
    proc_b = _run_sync(
        repo_root=public, internal=internal_b, manifest=manifest, push=True
    )
    assert proc_b.returncode != 0
    assert not (internal_b / ".git" / "rebase-merge").exists()
    assert not (internal_b / ".git" / "rebase-apply").exists()



@pytest.fixture
def guard_repos(tmp_path: Path) -> dict[str, Path]:
    remote = tmp_path / "baklog-internal-remote.git"
    _init_bare_remote(remote)
    public = tmp_path / "public"
    internal = tmp_path / "internal"
    _init_repo(public, origin="https://github.com/Ogrods/BAKLOG.git")
    _init_repo(internal, origin=str(remote))
    (public / "keep.txt").write_text("public\n", encoding="utf-8")
    _git(public, "add", "-A")
    _git(public, "commit", "-m", "public base")

    (internal / "README.md").write_text("internal\n", encoding="utf-8")
    (internal / "tracker.html").write_text("canonical tracker\n", encoding="utf-8")
    (internal / "tracker-git.html").write_text("canonical git snapshot\n", encoding="utf-8")
    (internal / "notes.txt").write_text("original notes\n", encoding="utf-8")
    (internal / "draft.txt").write_text("base draft\n", encoding="utf-8")
    _git(internal, "add", "-A")
    _git(internal, "commit", "-m", "internal base")
    _git(internal, "push", "-u", "origin", "main")

    manifest = tmp_path / "manifest.txt"
    manifest.write_text("notes.txt\ntracker.html\ntracker-git.html\ndocs/\n", encoding="utf-8")
    return {
        "public": public,
        "internal": internal,
        "remote": remote,
        "manifest": manifest,
    }


def _sync_guard(repos: dict[str, Path], **kwargs) -> subprocess.CompletedProcess[str]:
    return _run_sync(
        repo_root=repos["public"],
        internal=repos["internal"],
        manifest=repos["manifest"],
        **kwargs,
    )


def _snapshot(repo: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(repo)): p.read_bytes()
        for p in repo.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(repo).parts
    }


def _ok(proc: subprocess.CompletedProcess[str]) -> None:
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="PowerShell sync script")


@windows_only
@pytest.mark.parametrize("public_content", ["stale public copy\n", ""])
def test_sync_preserves_private_trackers_and_pushes_direct_edits(
    guard_repos: dict[str, Path], public_content: str
) -> None:
    public, internal, remote = (guard_repos[k] for k in ("public", "internal", "remote"))
    for name in ("tracker.html", "tracker-git.html"):
        (public / name).write_text(public_content, encoding="utf-8")
    (public / "notes.txt").write_text("new notes\n", encoding="utf-8")

    _ok(_sync_guard(guard_repos, push=True))
    assert _git(remote, "show", "main:tracker.html") == "canonical tracker"
    assert _git(remote, "show", "main:tracker-git.html") == "canonical git snapshot"
    assert _git(remote, "show", "main:notes.txt") == "new notes"

    (internal / "tracker.html").write_text("direct tracker edit\n", encoding="utf-8")
    (internal / "tracker-git.html").write_text("direct snapshot edit\n", encoding="utf-8")
    _ok(_sync_guard(guard_repos, push=True, message="tracker: direct edits"))
    assert _git(remote, "show", "main:tracker.html") == "direct tracker edit"
    assert _git(remote, "show", "main:tracker-git.html") == "direct snapshot edit"
    assert _git(internal, "status", "--porcelain") == ""


@windows_only
def test_sync_does_not_create_private_trackers_from_public_copies(
    guard_repos: dict[str, Path],
) -> None:
    public, internal = guard_repos["public"], guard_repos["internal"]
    _git(internal, "rm", "tracker.html", "tracker-git.html")
    _git(internal, "commit", "-m", "remove private trackers")
    (public / "tracker.html").write_text("public tracker\n", encoding="utf-8")
    (public / "tracker-git.html").write_text("", encoding="utf-8")
    guard_repos["manifest"].write_text("./tracker.html\nTRACKER-GIT.html\n", encoding="utf-8")

    _ok(_sync_guard(guard_repos))
    assert not (internal / "tracker.html").exists()
    assert not (internal / "tracker-git.html").exists()


@windows_only
@pytest.mark.parametrize(
    ("location", "empty_path"),
    [
        ("public", "z-empty.txt"),
        ("public", "docs/nested/.hidden.txt"),
        ("internal", "tracker.html"),
        ("internal", "tracker-git.html"),
    ],
)
def test_sync_rejects_empty_files_before_any_copy(
    guard_repos: dict[str, Path], location: str, empty_path: str
) -> None:
    public, internal, remote = (guard_repos[k] for k in ("public", "internal", "remote"))
    (public / "notes.txt").write_text("changed notes\n", encoding="utf-8")
    (public / "docs" / "nested").mkdir(parents=True)
    (public / "docs" / "nested" / "a.txt").write_text("valid doc\n", encoding="utf-8")
    empty = guard_repos[location] / empty_path
    empty.parent.mkdir(parents=True, exist_ok=True)
    empty.write_bytes(b"")
    guard_repos["manifest"].write_text(
        "notes.txt\ndocs/\nz-empty.txt\ntracker.html\ntracker-git.html\n",
        encoding="utf-8",
    )
    before = _snapshot(internal)
    head = _git(internal, "rev-parse", "HEAD")

    proc = _sync_guard(guard_repos, push=True)
    assert proc.returncode != 0
    assert "empty file" in f"{proc.stdout}\n{proc.stderr}"
    assert _snapshot(internal) == before
    assert _git(internal, "rev-parse", "HEAD") == head
    assert _git(remote, "rev-parse", "main") == head


@windows_only
def test_sync_allows_empty_directories(guard_repos: dict[str, Path]) -> None:
    public, internal = guard_repos["public"], guard_repos["internal"]
    (public / "docs" / "empty-directory").mkdir(parents=True)
    (public / "docs" / "valid.txt").write_text("valid doc\n", encoding="utf-8")
    (public / "notes.txt").write_text("changed notes\n", encoding="utf-8")
    _ok(_sync_guard(guard_repos))
    assert (internal / "notes.txt").read_text(encoding="utf-8") == "changed notes\n"


@windows_only
@pytest.mark.parametrize("manifest_conflict", [False, True])
def test_sync_stops_before_push_on_autostash_conflict(
    guard_repos: dict[str, Path], tmp_path: Path, manifest_conflict: bool
) -> None:
    public, internal, remote = (guard_repos[k] for k in ("public", "internal", "remote"))
    (internal / "SYNC-MANIFEST.txt").write_text("base sync metadata\n", encoding="utf-8")
    _git(internal, "add", "SYNC-MANIFEST.txt")
    _git(internal, "commit", "-m", "seed sync metadata")
    _git(internal, "push", "origin", "main")

    other = tmp_path / "other"
    _git(tmp_path, "clone", "-b", "main", str(remote), str(other))
    _git(other, "config", "user.email", "baklog-test@example.com")
    _git(other, "config", "user.name", "baklog-test")
    (other / "draft.txt").write_text("remote draft\n", encoding="utf-8")
    if manifest_conflict:
        (other / "SYNC-MANIFEST.txt").write_text("remote sync metadata\n", encoding="utf-8")
    _git(other, "add", "-A")
    _git(other, "commit", "-m", "remote change")
    _git(other, "push", "origin", "main")
    remote_head = _git(remote, "rev-parse", "main")

    (internal / "draft.txt").write_text("local uncommitted draft\n", encoding="utf-8")
    (public / "notes.txt").write_text("local notes\n", encoding="utf-8")

    proc = _sync_guard(guard_repos, push=True)
    assert proc.returncode != 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "unresolved conflicts" in f"{proc.stdout}\n{proc.stderr}"
    assert _git(remote, "rev-parse", "main") == remote_head
    assert "draft.txt" in _git(internal, "ls-files", "--unmerged")
    assert "autostash" in _git(internal, "stash", "list")

    # A later run must not copy over or stage the unresolved conflict.
    before = _snapshot(internal)
    (public / "notes.txt").write_text("another local change\n", encoding="utf-8")
    retry = _sync_guard(guard_repos, push=True)
    assert retry.returncode != 0
    assert "unresolved conflicts" in f"{retry.stdout}\n{retry.stderr}"
    assert _snapshot(internal) == before
    assert _git(remote, "rev-parse", "main") == remote_head


def _run_hook(repos: dict[str, Path]) -> subprocess.CompletedProcess[str]:
    public = repos["public"]
    scripts = public / "scripts"
    (scripts / "hooks").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SYNC_PS1, scripts / "sync-internal-repo.ps1")
    shutil.copyfile(HOOK_PS1, scripts / "hooks" / "pre-push-internal.ps1")
    shutil.copyfile(repos["manifest"], scripts / "internal-manifest.txt")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.pop("BAKLOG_SKIP_INTERNAL_SYNC", None)
    env["GIT_DIR"] = str(public / ".git")
    return subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(scripts / "hooks" / "pre-push-internal.ps1"),
            "-InternalRepo",
            str(repos["internal"]),
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=public,
    )


@windows_only
def test_pre_push_ignores_public_trackers_and_syncs_private_edits(
    guard_repos: dict[str, Path],
) -> None:
    public, internal, remote = (guard_repos[k] for k in ("public", "internal", "remote"))
    _ok(_sync_guard(guard_repos, push=True))
    public_head = _git(public, "rev-parse", "HEAD")

    # Make the recorded sync older than any subsequent file writes.
    sync_manifest = internal / "SYNC-MANIFEST.txt"
    sync_manifest.write_text("Synced:   2020-01-01T00:00:00\n", encoding="utf-8")
    _git(internal, "add", "SYNC-MANIFEST.txt")
    _git(internal, "commit", "-m", "age sync metadata")
    _git(internal, "push", "origin", "main")
    initial = _git(remote, "rev-parse", "main")

    (public / "tracker.html").write_text("", encoding="utf-8")
    (public / "tracker-git.html").write_text("stale snapshot\n", encoding="utf-8")
    skipped = _run_hook(guard_repos)
    _ok(skipped)
    assert "unchanged since last sync" in skipped.stdout
    assert _git(remote, "rev-parse", "main") == initial

    (internal / "tracker.html").write_text("private edit via hook\n", encoding="utf-8")
    _ok(_run_hook(guard_repos))
    assert _git(remote, "show", "main:tracker.html") == "private edit via hook"

    (internal / "tracker-git.html").write_text("committed private snapshot\n", encoding="utf-8")
    _git(internal, "add", "tracker-git.html")
    _git(internal, "commit", "-m", "private snapshot")
    _ok(_run_hook(guard_repos))
    assert _git(remote, "show", "main:tracker-git.html") == "committed private snapshot"

    (public / "notes.txt").write_bytes(b"")
    before = _git(remote, "rev-parse", "main")
    failed = _run_hook(guard_repos)
    assert failed.returncode != 0
    assert "empty file" in f"{failed.stdout}\n{failed.stderr}"
    assert _git(remote, "rev-parse", "main") == before
    assert _git(public, "rev-parse", "HEAD") == public_head
