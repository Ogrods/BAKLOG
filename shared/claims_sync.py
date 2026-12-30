"""Commit + push owner claim decisions in the private baklog-internal clone.

Admin "Save and sync" calls this so CI (which checks out baklog-internal)
sees the same approvals as the maintainer's machine. Only ``claims/`` is
staged; nothing else in the private clone is touched.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from shared.claims_paths import (
    CLAIMS_SUBDIR,
    CURATED_SCRAPE,
    SCRAPE_NAME,
    internal_repo_dir,
    resolve_scrape_path,
)

Runner = Callable[..., subprocess.CompletedProcess]

GIT_TIMEOUT_SEC = 60
# Feed pushes run pre-push hooks (leak checks and related tests).
FEED_PUSH_TIMEOUT_SEC = 600
FEED_WORKTREE_TIMEOUT_SEC = 180


class ClaimsSyncError(RuntimeError):
    pass


def run_utf8_subprocess(
    runner: Runner,
    cmd: list[str],
    *,
    timeout: float = GIT_TIMEOUT_SEC,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run a text subprocess with explicit UTF-8 decoding (safe on Windows cp1252)."""
    kwargs: dict[str, object] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "check": False,
    }
    if cwd is not None:
        kwargs["cwd"] = str(cwd)
    if env is not None:
        kwargs["env"] = env
    try:
        return runner(cmd, **kwargs)
    except TypeError:
        # Support minimal test runner stubs that do not accept encoding/errors.
        kwargs.pop("encoding", None)
        kwargs.pop("errors", None)
        return runner(cmd, **kwargs)


def _git(
    runner: Runner,
    repo: Path,
    *args: str,
    timeout: float | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    return run_utf8_subprocess(
        runner,
        ["git", "-C", str(repo), *args],
        timeout=GIT_TIMEOUT_SEC if timeout is None else timeout,
        env=env,
    )


def _check(proc: subprocess.CompletedProcess, what: str) -> None:
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit {proc.returncode}"
        raise ClaimsSyncError(f"{what} failed: {tail}")


def _resolve_upstream(runner: Runner, internal: Path) -> tuple[str, str]:
    """Return ``(remote, branch)`` for a single-onto rebase.

    Never consults FETCH_HEAD: a multi-ref fetch there is what makes bare
    ``git pull --rebase`` die with "Cannot rebase onto multiple branches".
    """
    head = _git(runner, internal, "rev-parse", "--abbrev-ref", "HEAD")
    _check(head, "git rev-parse HEAD")
    branch = head.stdout.strip()
    if not branch or branch == "HEAD":
        raise ClaimsSyncError(
            "baklog-internal is detached HEAD; check out master/main before sync"
        )

    upstream = _git(runner, internal, "rev-parse", "--abbrev-ref", "@{upstream}")
    if upstream.returncode == 0:
        ref = upstream.stdout.strip()
        if "/" in ref:
            remote, _, tracked = ref.partition("/")
            if remote and tracked:
                return remote, tracked

    return "origin", branch


def _pull_rebase(runner: Runner, internal: Path) -> None:
    """Fetch one upstream ref, then rebase --autostash onto it (never ``git pull``)."""
    remote, branch = _resolve_upstream(runner, internal)
    onto = f"{remote}/{branch}"
    fetch = _git(runner, internal, "fetch", "-q", remote, branch)
    if fetch.returncode != 0:
        _check(fetch, "git fetch")
    rebase = _git(runner, internal, "rebase", "--autostash", onto)
    if rebase.returncode != 0:
        _git(runner, internal, "rebase", "--abort")
        _check(rebase, "git rebase")
    # Autostash restore can leave unmerged paths even when rebase itself exits 0.
    assert_no_unmerged_paths(runner, internal)


def _unmerged_paths(runner: Runner, internal: Path) -> list[str]:
    proc = _git(runner, internal, "ls-files", "--unmerged")
    _check(proc, "git ls-files --unmerged")
    paths: list[str] = []
    seen: set[str] = set()
    for line in (proc.stdout or "").splitlines():
        if "\t" in line:
            path = line.split("\t", 1)[1].strip()
        else:
            parts = line.split()
            path = parts[-1] if parts else ""
        if path and path not in seen:
            seen.add(path)
            paths.append(path)
    return paths


def assert_no_unmerged_paths(runner: Runner, internal: Path) -> None:
    """Raise when the private clone still has unresolved index entries."""
    paths = _unmerged_paths(runner, internal)
    if not paths:
        return
    shown = ", ".join(paths[:8])
    extra = "" if len(paths) <= 8 else f" (+{len(paths) - 8} more)"
    raise ClaimsSyncError(
        f"baklog-internal has unresolved merge conflicts ({shown}{extra}). "
        "Resolve them before syncing or building claims."
    )


def assert_claims_clone_ready(
    repo_root: Path, *, runner: Runner = subprocess.run
) -> None:
    """Refuse claims work when the sibling clone still has unmerged paths."""
    internal = internal_repo_dir(repo_root)
    if internal is None or not (internal / CLAIMS_SUBDIR).is_dir():
        return
    assert_no_unmerged_paths(runner, internal)


def _share_newer_local_scrape(repo_root: Path, internal: Path) -> bool:
    """Copy the local scrape into ``claims/`` when it is newer than CI's."""
    local = Path(repo_root) / CURATED_SCRAPE
    shared = internal / CLAIMS_SUBDIR / SCRAPE_NAME
    if not local.is_file() or resolve_scrape_path(repo_root, local) != local:
        return False
    from shared.claims_history import earliest_first_seen, read_feed, rows_by_id
    from shared.free_claims_sources import carry_claim_enrichment

    data = local.read_bytes()
    try:
        local_doc = read_feed(local)
    except (OSError, ValueError) as exc:
        raise ClaimsSyncError(f"cannot sync unreadable claims scrape {local.name}: {exc}") from exc
    if shared.is_file():
        try:
            shared_doc = read_feed(shared)
        except (OSError, ValueError):
            shared_doc = None
        if shared_doc is not None:
            previous = rows_by_id(shared_doc)
            changed = False
            merged_items = []
            for item in local_doc["items"]:
                prior = (
                    previous.get(str(item.get("id") or "").strip())
                    if isinstance(item, dict)
                    else None
                )
                if prior:
                    row = carry_claim_enrichment(item, prior)
                    first = earliest_first_seen(item.get("first_seen"), prior.get("first_seen"))
                    if first:
                        row["first_seen"] = first
                    changed = changed or row != item
                    merged_items.append(row)
                else:
                    merged_items.append(item)
            if changed:
                local_doc["items"] = merged_items
                data = json.dumps(local_doc, indent=2, ensure_ascii=False).encode("utf-8")
    if shared.is_file() and shared.read_bytes() == data:
        return False
    fd, tmp_name = tempfile.mkstemp(dir=shared.parent, prefix=shared.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, shared)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return True


def pull_claims_decisions(
    repo_root: Path, *, runner: Runner = subprocess.run
) -> dict:
    """Retrieve private decisions before building, without publishing local changes."""
    internal = internal_repo_dir(repo_root)
    if internal is None or not (internal / CLAIMS_SUBDIR).is_dir():
        raise ClaimsSyncError("baklog-internal/claims not found next to this repo")
    _pull_rebase(runner, internal)
    return {"changed": False}


def sync_claims_decisions(
    repo_root: Path,
    *,
    message: str = "claims: owner decisions from admin",
    runner: Runner = subprocess.run,
    push: bool = True,
) -> dict:
    """Stage ``claims/``, commit if changed, rebase on origin, push.

    Returns ``{"changed": bool, "sha": str, "pushed": bool}``. Raises
    ``ClaimsSyncError`` when the clone is missing or git fails; a rebase
    conflict is aborted so the clone is never left mid-rebase.
    """
    internal = internal_repo_dir(repo_root)
    if internal is None or not (internal / CLAIMS_SUBDIR).is_dir():
        raise ClaimsSyncError("baklog-internal/claims not found next to this repo")

    if push:
        # Pull before touching the scrape: CI commits it every run, so copying ours
        # onto a stale base would conflict on rebase.
        _pull_rebase(runner, internal)
    _share_newer_local_scrape(repo_root, internal)
    _check(_git(runner, internal, "add", "--", CLAIMS_SUBDIR), "git add")
    staged = _git(runner, internal, "diff", "--cached", "--quiet", "--", CLAIMS_SUBDIR)
    changed = staged.returncode == 1
    if staged.returncode not in (0, 1):
        _check(staged, "git diff")
    if changed:
        _check(
            _git(runner, internal, "commit", "-q", "-m", message, "--", CLAIMS_SUBDIR),
            "git commit",
        )

    pushed = False
    if push:
        _pull_rebase(runner, internal)
        # Push even when unchanged: an earlier sync may have committed but failed to push.
        _check(_git(runner, internal, "push", "-q"), "git push")
        pushed = True

    head = _git(runner, internal, "rev-parse", "--short", "HEAD")
    _check(head, "git rev-parse")
    return {"changed": changed, "sha": head.stdout.strip(), "pushed": pushed}


INGEST_WORKFLOW = "claims-ingest.yml"
PUBLIC_REPO_ENV = "BAKLOG_PUBLIC_REPO"
DEFAULT_PUBLIC_REPO = "Ogrods/BAKLOG"


def dispatch_claims_ingest(*, runner: Runner = subprocess.run) -> dict:
    """Start the public repo's Claims ingest run with the maintainer's ``gh`` login.

    That run rebuilds the feed from the synced decisions and opens (and, when
    every added id is vetted, auto-merges) the feed PR. Returns
    ``{"workflow": str, "url": str}``; raises ``ClaimsSyncError`` on failure.
    """
    repo = os.environ.get(PUBLIC_REPO_ENV, "").strip() or DEFAULT_PUBLIC_REPO
    try:
        proc = run_utf8_subprocess(
            runner,
            ["gh", "workflow", "run", INGEST_WORKFLOW, "-R", repo],
            timeout=GIT_TIMEOUT_SEC,
        )
    except FileNotFoundError as exc:
        raise ClaimsSyncError("GitHub CLI (gh) not found on PATH") from exc
    _check(proc, "gh workflow run")
    return {
        "workflow": INGEST_WORKFLOW,
        "url": f"https://github.com/{repo}/actions/workflows/{INGEST_WORKFLOW}",
    }
