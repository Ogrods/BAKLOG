"""Commit local free-claims feed onto the sticky refresh branch (admin Publish).

Admin Publish builds ``web/free-claims.json`` + ``curated/free_claims.fallback.json``
on disk. This module copies those bytes onto a temporary worktree based on
``origin/main``, force-pushes ``chore/claims-feed-refresh``, and opens/updates
the Refresh free-claims feed PR - without dispatching Claims ingest (which
would rebuild from scratch and race the sticky branch).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from shared.claims_paths import resolve_approved_path, resolve_auto_decisions_path
from shared.claims_sync import (
    DEFAULT_PUBLIC_REPO,
    FEED_PUSH_TIMEOUT_SEC,
    FEED_WORKTREE_TIMEOUT_SEC,
    GIT_TIMEOUT_SEC,
    PUBLIC_REPO_ENV,
    ClaimsSyncError,
    Runner,
    _check,
    _git,
    run_utf8_subprocess,
)

FEED_WEB = Path("web") / "free-claims.json"
FEED_FALLBACK = Path("curated") / "free_claims.fallback.json"
FEED_PATHS = (FEED_WEB, FEED_FALLBACK)
STICKY_BRANCH = "chore/claims-feed-refresh"
FEED_COMMIT_MSG = "Refresh free-claims feed"
PR_TITLE = "Refresh free-claims feed"
MANUAL_INPUT = Path("free-claims.input.json")

LOG = logging.getLogger(__name__)


def _public_repo_slug() -> str:
    return os.environ.get(PUBLIC_REPO_ENV, "").strip() or DEFAULT_PUBLIC_REPO


def _utf8_python_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _gh(runner: Runner, *args: str) -> subprocess.CompletedProcess:
    try:
        return run_utf8_subprocess(runner, ["gh", *args], timeout=GIT_TIMEOUT_SEC)
    except FileNotFoundError as exc:
        raise ClaimsSyncError("GitHub CLI (gh) not found on PATH") from exc


def _read_json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ClaimsSyncError(f"cannot read {path}: {exc}") from exc
    return doc if isinstance(doc, dict) else {}


def _show_origin_main_file(runner: Runner, repo: Path, rel: Path) -> bytes | None:
    """Blob for ``origin/main:<rel>``, or None when missing."""
    raw = runner(
        ["git", "-C", str(repo), "show", f"origin/main:{rel.as_posix()}"],
        capture_output=True,
        timeout=GIT_TIMEOUT_SEC,
        check=False,
    )
    if raw.returncode != 0:
        return None
    out = raw.stdout
    if isinstance(out, (bytes, bytearray)):
        return bytes(out)
    return str(out or "").encode("utf-8")


def _fingerprint_changed(repo_root: Path, before_path: Path, after_path: Path, runner: Runner) -> bool:
    """True when claimable fingerprint differs (exit 3 from script = unchanged)."""
    script = Path(repo_root) / "scripts" / "claims_feed_fingerprint.py"
    if not script.is_file():
        # Tests / thin trees: fall back to raw JSON compare of items ids + claim_url.
        before = _read_json(before_path).get("items") or []
        after = _read_json(after_path).get("items") or []
        return before != after
    try:
        proc = run_utf8_subprocess(
            runner,
            [sys.executable, str(script), "--before", str(before_path), "--after", str(after_path)],
            timeout=GIT_TIMEOUT_SEC,
            cwd=str(repo_root),
            env=_utf8_python_env(),
        )
    except FileNotFoundError as exc:
        raise ClaimsSyncError(f"python not found for fingerprint: {exc}") from exc
    if proc.returncode == 3:
        return False
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit {proc.returncode}"
        raise ClaimsSyncError(f"claims_feed_fingerprint failed: {tail}")
    return True


def _added_ids_vetted(repo_root: Path, before_path: Path, after_path: Path, runner: Runner) -> bool:
    """Mirror Claims ingest verify-added (exit 0 = auto-merge OK, 3 = needs review)."""
    script = Path(repo_root) / "scripts" / "claims_autopilot.py"
    approved = resolve_approved_path(repo_root)
    decisions = resolve_auto_decisions_path(repo_root)
    if not script.is_file() or decisions is None or not approved.is_file():
        # Without autopilot artifacts, only allow auto-merge when no new ids.
        before_ids = {
            str(it.get("id"))
            for it in (_read_json(before_path).get("items") or [])
            if isinstance(it, dict)
        }
        after_ids = {
            str(it.get("id"))
            for it in (_read_json(after_path).get("items") or [])
            if isinstance(it, dict)
        }
        return not (after_ids - before_ids)
    cmd = [
        sys.executable,
        str(script),
        "verify-added",
        "--before",
        str(before_path),
        "--after",
        str(after_path),
        "--approved",
        str(approved),
        "--decisions",
        str(decisions),
    ]
    manual = Path(repo_root) / MANUAL_INPUT
    if manual.is_file():
        cmd.extend(["--manual", str(manual)])
    proc = run_utf8_subprocess(
        runner,
        cmd,
        timeout=GIT_TIMEOUT_SEC,
        cwd=str(repo_root),
        env=_utf8_python_env(),
    )
    if proc.returncode == 0:
        return True
    if proc.returncode == 3:
        return False
    detail = (proc.stderr or proc.stdout or "").strip().splitlines()
    tail = detail[-1] if detail else f"exit {proc.returncode}"
    raise ClaimsSyncError(f"claims_autopilot verify-added failed: {tail}")


def _pr_body(*, auto_merge: bool) -> str:
    lines = [
        "## Summary",
        "",
        "Admin Publish refreshed the free-claims feed from the local build.",
    ]
    if auto_merge:
        lines.append(
            "Every added claim is owner- or autopilot-approved, so squash auto-merge is on."
        )
    else:
        lines.append(
            "Some added claims are not vetted yet, or a published claim's link moved to a "
            "new domain, so this PR needs a human merge."
        )
    lines.extend(
        [
            "",
            "Merge publishes to baklog.app via the normal web deploy.",
        ]
    )
    return "\n".join(lines) + "\n"


def _close_stale_sticky_pr(runner: Runner, repo_slug: str) -> None:
    listed = _gh(
        runner,
        "pr",
        "list",
        "--repo",
        repo_slug,
        "--head",
        STICKY_BRANCH,
        "--state",
        "open",
        "--json",
        "number",
        "--jq",
        ".[0].number // empty",
    )
    _check(listed, "gh pr list")
    number = (listed.stdout or "").strip()
    if not number:
        return
    closed = _gh(
        runner,
        "pr",
        "close",
        number,
        "--repo",
        repo_slug,
        "--delete-branch",
        "--comment",
        "Closed by admin Publish: the local feed now matches main.",
    )
    _check(closed, "gh pr close")


def _open_or_update_sticky_pr(
    runner: Runner,
    repo_slug: str,
    *,
    auto_merge: bool,
    body: str,
) -> dict:
    """Create or edit the sticky PR; toggle auto-merge.

    Returns ``{"pr_url", "auto_merge", "warning"}``. Auto-merge failures after
    a successful push are soft (warning only) so Publish still returns the PR.
    """
    fd, body_name = tempfile.mkstemp(prefix="baklog-feed-pr-", suffix=".md")
    os.close(fd)
    body_file = Path(body_name)
    try:
        body_file.write_text(body, encoding="utf-8")
        listed = _gh(
            runner,
            "pr",
            "list",
            "--repo",
            repo_slug,
            "--head",
            STICKY_BRANCH,
            "--state",
            "open",
            "--json",
            "number,url",
            "--jq",
            ".[0] // empty",
        )
        _check(listed, "gh pr list")
        raw = (listed.stdout or "").strip()
        pr_number = ""
        pr_url = ""
        if raw and raw != "null":
            try:
                row = json.loads(raw)
            except ValueError:
                row = {}
            if isinstance(row, dict):
                pr_number = str(row.get("number") or "").strip()
                pr_url = str(row.get("url") or "").strip()
        if pr_number:
            edited = _gh(
                runner,
                "pr",
                "edit",
                pr_number,
                "--repo",
                repo_slug,
                "--body-file",
                str(body_file),
            )
            _check(edited, "gh pr edit")
        else:
            created = _gh(
                runner,
                "pr",
                "create",
                "--repo",
                repo_slug,
                "--base",
                "main",
                "--head",
                STICKY_BRANCH,
                "--title",
                PR_TITLE,
                "--body-file",
                str(body_file),
            )
            _check(created, "gh pr create")
            pr_url = (created.stdout or "").strip()
            listed2 = _gh(
                runner,
                "pr",
                "list",
                "--repo",
                repo_slug,
                "--head",
                STICKY_BRANCH,
                "--state",
                "open",
                "--json",
                "number,url",
                "--jq",
                ".[0] // empty",
            )
            _check(listed2, "gh pr list")
            raw2 = (listed2.stdout or "").strip()
            if raw2 and raw2 != "null":
                try:
                    row2 = json.loads(raw2)
                except ValueError:
                    row2 = {}
                if isinstance(row2, dict):
                    pr_number = str(row2.get("number") or "").strip()
                    pr_url = str(row2.get("url") or pr_url).strip()
            if not pr_number:
                raise ClaimsSyncError(
                    "PR create reported success but no open PR found for "
                    f"{STICKY_BRANCH}"
                )

        warning = None
        if auto_merge:
            merge = _gh(
                runner,
                "pr",
                "merge",
                pr_number,
                "--repo",
                repo_slug,
                "--squash",
                "--auto",
            )
            # Sticky branch already has the feed bytes; do not fail the whole
            # Publish if GitHub refuses --auto (checks pending, branch rules).
            if merge.returncode != 0:
                detail = (merge.stderr or merge.stdout or "").strip().splitlines()
                tail = detail[-1] if detail else f"exit {merge.returncode}"
                warning = f"gh pr merge --auto failed: {tail}"
                auto_merge = False
        else:
            view = _gh(
                runner,
                "pr",
                "view",
                pr_number,
                "--repo",
                repo_slug,
                "--json",
                "autoMergeRequest",
                "--jq",
                ".autoMergeRequest != null",
            )
            if view.returncode == 0 and (view.stdout or "").strip() == "true":
                disabled = _gh(
                    runner,
                    "pr",
                    "merge",
                    pr_number,
                    "--repo",
                    repo_slug,
                    "--disable-auto",
                )
                if disabled.returncode != 0:
                    detail = (disabled.stderr or disabled.stdout or "").strip().splitlines()
                    tail = detail[-1] if detail else f"exit {disabled.returncode}"
                    warning = f"gh pr merge --disable-auto failed: {tail}"

        if not pr_url:
            pr_url = f"https://github.com/{repo_slug}/pull/{pr_number}"
        return {"pr_url": pr_url, "auto_merge": auto_merge, "warning": warning}
    finally:
        body_file.unlink(missing_ok=True)


def _configure_worktree_identity(runner: Runner, worktree: Path) -> None:
    for key, val in (
        ("user.email", "41898282+github-actions[bot]@users.noreply.github.com"),
        ("user.name", "github-actions[bot]"),
    ):
        _check(_git(runner, worktree, "config", key, val), f"git config {key}")


def _remote_has_local_commit(runner: Runner, worktree: Path) -> bool:
    """Query origin directly; local remote-tracking refs may be out of date."""
    ref = f"refs/heads/{STICKY_BRANCH}"
    try:
        local = _git(runner, worktree, "rev-parse", "--verify", "HEAD")
        _check(local, "git rev-parse HEAD")
        local_sha = (local.stdout or "").strip()
        if not local_sha:
            return False
        remote = _git(runner, worktree, "ls-remote", "origin", ref)
        _check(remote, "git ls-remote sticky branch")
    except (ClaimsSyncError, subprocess.TimeoutExpired, OSError) as exc:
        LOG.warning("Could not verify %s after push timeout: %s", STICKY_BRANCH, exc)
        return False
    for line in (remote.stdout or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == ref and parts[0] == local_sha:
            return True
    return False


def _push_sticky_branch(runner: Runner, worktree: Path) -> None:
    # This temporary worktree only publishes feed data. Skip unrelated internal
    # doc sync while keeping the pre-push leak checks, trailer checks, and tests.
    env = os.environ.copy()
    env["BAKLOG_SKIP_INTERNAL_SYNC"] = "1"
    try:
        pushed = _git(
            runner,
            worktree,
            "push",
            "-u",
            "origin",
            f"HEAD:{STICKY_BRANCH}",
            "--force",
            timeout=FEED_PUSH_TIMEOUT_SEC,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        if _remote_has_local_commit(runner, worktree):
            LOG.warning(
                "Feed push timed out after %s seconds, but %s is at the local commit; continuing with the PR",
                FEED_PUSH_TIMEOUT_SEC,
                STICKY_BRANCH,
            )
            return
        raise ClaimsSyncError(
            f"Pushing the free-claims feed to {STICKY_BRANCH} timed out after "
            f"{FEED_PUSH_TIMEOUT_SEC} seconds, and the remote branch could not be confirmed "
            "to contain this commit. The feed was saved locally; retry Publish."
        ) from exc
    _check(pushed, "git push sticky branch")


def _run_publish_audit(runner: Runner, root: Path) -> None:
    script = root / "scripts" / "audit_free_surface_data.py"
    if not script.is_file():
        # Minimal publisher checkouts may contain only feed data. The public
        # repository and CI always include the audit script.
        return
    with tempfile.TemporaryDirectory(prefix="baklog-feed-audit-") as tmp:
        out = Path(tmp)
        cmd = [
            sys.executable,
            str(script),
            "--fail-on",
            "high",
            "--out",
            str(out / "report.json"),
            "--baseline-out",
            str(out / "baseline.json"),
            "--csv-out",
            str(out / "rows.csv"),
            "--findings-out",
            str(out / "findings.yaml"),
            "--handoff-out",
            str(out / "handoff.md"),
        ]
        proc = run_utf8_subprocess(
            runner, cmd, timeout=120, cwd=str(root), env=_utf8_python_env()
        )
    if proc.returncode != 0:
        detail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-8:])
        raise ClaimsSyncError(f"free-claims data audit failed: {detail}")


def validate_publish_candidate(
    repo_root: Path,
    *,
    runner: Runner = subprocess.run,
    fetch: bool = True,
    audit: bool = True,
) -> dict:
    """Validate local feed files against the published main feed."""
    from shared.claims_feed_validate import (
        ClaimsValidationError,
        load_approved,
        load_manual_ids,
        unexplained_title_changes,
        validate_files,
    )

    root = Path(repo_root).resolve()
    if fetch:
        _check(_git(runner, root, "fetch", "-q", "origin", "main"), "git fetch origin main")
    main_blob = _show_origin_main_file(runner, root, FEED_WEB)
    before = None
    try:
        if main_blob is None:
            if fetch:
                raise ClaimsValidationError(["cannot read baseline origin/main:web/free-claims.json"])
        else:
            before = json.loads(main_blob.decode("utf-8-sig"))
            if not isinstance(before, dict) or not isinstance(before.get("items"), list):
                raise ClaimsValidationError(["baseline origin/main feed is invalid"])
        approved = load_approved(resolve_approved_path(root))
        doc = validate_files(
            root / FEED_WEB,
            root / FEED_FALLBACK,
            before=before,
            approved=approved,
            manual_ids=load_manual_ids(root, approved),
        )
    except ClaimsValidationError as exc:
        raise ClaimsSyncError(str(exc)) from exc
    except ValueError as exc:
        raise ClaimsSyncError(f"free-claims feed validation failed: {exc}") from exc
    if audit:
        _run_publish_audit(runner, root)
    return {
        "title_changes": unexplained_title_changes(before, doc, approved),
        "before": main_blob,
    }


def _disable_open_feed_automerge(runner: Runner, repo_slug: str) -> None:
    """Keep an earlier open feed PR from merging after a rejected publish."""
    try:
        listed = _gh(
            runner, "pr", "list", "--repo", repo_slug, "--head", STICKY_BRANCH,
            "--state", "open", "--json", "number", "--jq", ".[0].number // empty",
        )
        number = (listed.stdout or "").strip() if listed.returncode == 0 else ""
        if number:
            _gh(runner, "pr", "merge", number, "--repo", repo_slug, "--disable-auto")
    except (ClaimsSyncError, OSError, subprocess.TimeoutExpired):
        LOG.warning("Could not disable auto-merge on the open free-claims PR")


def _require_feed_automerge_disabled(runner: Runner, repo_slug: str) -> None:
    """Revoke auto-merge before pushing a feed that requires human review."""
    def list_prs() -> list[dict]:
        listed = _gh(
            runner, "pr", "list", "--repo", repo_slug, "--head", STICKY_BRANCH,
            "--state", "open", "--json", "number,autoMergeRequest",
        )
        _check(listed, "gh pr list")
        try:
            rows = json.loads(listed.stdout or "")
        except ValueError as exc:
            raise ClaimsSyncError("cannot determine free-claims PR auto-merge state") from exc
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or not row.get("number") or "autoMergeRequest" not in row
            for row in rows
        ):
            raise ClaimsSyncError("cannot determine free-claims PR auto-merge state")
        return rows

    try:
        rows = list_prs()
        enabled = [row for row in rows if row["autoMergeRequest"] is not None]
        for row in enabled:
            disabled = _gh(
                runner, "pr", "merge", str(row["number"]), "--repo", repo_slug, "--disable-auto"
            )
            _check(disabled, "gh pr merge --disable-auto")
        if enabled and any(row["autoMergeRequest"] is not None for row in list_prs()):
            raise ClaimsSyncError("free-claims PR auto-merge is still enabled")
    except (ClaimsSyncError, OSError, subprocess.TimeoutExpired) as exc:
        raise ClaimsSyncError(
            f"refusing to push free-claims feed requiring review: {exc}"
        ) from exc


def publish_public_feed(
    repo_root: Path,
    *,
    runner: Runner = subprocess.run,
    push: bool = True,
) -> dict:
    """Push local built feed files to the sticky refresh branch + PR.

    Returns ``{"changed": bool, "sha": str|None, "pr_url": str|None,
    "url": str|None, "auto_merge": bool, "pushed": bool, "warning": str|None}``.
    ``url`` mirrors ``pr_url`` for admin toast compatibility.
    """
    root = Path(repo_root).resolve()
    for rel in FEED_PATHS:
        path = root / rel
        if not path.is_file():
            raise ClaimsSyncError(f"missing local feed file: {rel.as_posix()}")

    repo_slug = _public_repo_slug()
    if push:
        _check(_git(runner, root, "fetch", "-q", "origin", "main"), "git fetch origin main")

    before_dir = Path(tempfile.mkdtemp(prefix="baklog-feed-before-"))
    worktree: Path | None = None
    warning = None
    try:
        before_web = before_dir / "before-web.json"
        try:
            validation = validate_publish_candidate(root, runner=runner, fetch=False, audit=False)
            if push and validation["before"] is None:
                raise ClaimsSyncError(
                    "cannot read baseline origin/main:web/free-claims.json; refusing to publish"
                )
            _run_publish_audit(runner, root)
        except ClaimsSyncError:
            if push:
                _disable_open_feed_automerge(runner, repo_slug)
            raise
        main_blob = validation["before"]
        if main_blob is None:
            before_web.write_text('{"items":[]}\n', encoding="utf-8")
        else:
            before_web.write_bytes(main_blob)

        after_web = root / FEED_WEB
        fingerprint_differs = _fingerprint_changed(root, before_web, after_web, runner)
        if not fingerprint_differs:
            if push:
                _close_stale_sticky_pr(runner, repo_slug)
            return {
                "changed": False,
                "sha": None,
                "pr_url": None,
                "url": None,
                "auto_merge": False,
                "pushed": False,
                "warning": None,
            }

        auto_merge = _added_ids_vetted(root, before_web, after_web, runner)
        title_changes = validation["title_changes"]
        if title_changes:
            auto_merge = False

        wt_parent = Path(tempfile.mkdtemp(prefix="baklog-feed-wt-"))
        worktree = wt_parent / "tree"
        # Detached worktree from origin/main so the maintainer worktree is untouched.
        _check(
            _git(
                runner,
                root,
                "worktree",
                "add",
                "--detach",
                str(worktree),
                "origin/main",
                timeout=FEED_WORKTREE_TIMEOUT_SEC,
            ),
            "git worktree add",
        )
        _configure_worktree_identity(runner, worktree)
        _check(
            _git(runner, worktree, "checkout", "-B", STICKY_BRANCH),
            "git checkout sticky branch",
        )

        for rel in FEED_PATHS:
            dest = worktree / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            # Give the copied file a fresh mtime. Preserving the source mtime can
            # make Git miss a same-size change when both files fall in the same
            # second, causing Publish to return a false no-op.
            shutil.copy(root / rel, dest)

        from shared.claims_feed_validate import (
            ClaimsValidationError,
            load_approved,
            load_manual_ids,
            validate_files,
        )

        try:
            approved_now = load_approved(resolve_approved_path(root))
            validate_files(
                worktree / FEED_WEB,
                worktree / FEED_FALLBACK,
                before=json.loads(main_blob.decode("utf-8-sig")) if main_blob is not None else None,
                approved=approved_now,
                manual_ids=load_manual_ids(root, approved_now),
            )
        except ClaimsValidationError as exc:
            raise ClaimsSyncError(str(exc)) from exc

        _check(
            _git(runner, worktree, "add", "--", *[p.as_posix() for p in FEED_PATHS]),
            "git add feed",
        )
        staged = _git(
            runner,
            worktree,
            "diff",
            "--cached",
            "--quiet",
            "--",
            *[p.as_posix() for p in FEED_PATHS],
        )
        if staged.returncode not in (0, 1):
            _check(staged, "git diff --cached")
        if staged.returncode == 0:
            # Fingerprint said change but files match tip (e.g. race) - treat as noop.
            if push:
                _close_stale_sticky_pr(runner, repo_slug)
            return {
                "changed": False,
                "sha": None,
                "pr_url": None,
                "url": None,
                "auto_merge": False,
                "pushed": False,
                "warning": None,
            }

        _check(
            _git(runner, worktree, "commit", "-q", "-m", FEED_COMMIT_MSG),
            "git commit",
        )
        head = _git(runner, worktree, "rev-parse", "--short", "HEAD")
        _check(head, "git rev-parse")
        sha = head.stdout.strip()

        pr_url = None
        pushed = False
        if push:
            from shared.claims_feed_validate import unexplained_title_changes

            copied_changes = unexplained_title_changes(
                json.loads(main_blob.decode("utf-8-sig")) if main_blob is not None else None,
                _read_json(worktree / FEED_WEB),
                approved_now,
            )
            title_changes = sorted(set(title_changes) | set(copied_changes))
            if title_changes:
                auto_merge = False
                _require_feed_automerge_disabled(runner, repo_slug)
            _push_sticky_branch(runner, worktree)
            pushed = True
            pr_meta = _open_or_update_sticky_pr(
                runner,
                repo_slug,
                auto_merge=auto_merge,
                body=_pr_body(auto_merge=auto_merge)
                + (
                    "\nExisting claim titles changed without an owner override: "
                    + ", ".join(title_changes)
                    + ". Review before merging.\n"
                    if title_changes
                    else ""
                ),
            )
            pr_url = pr_meta.get("pr_url")
            auto_merge = bool(pr_meta.get("auto_merge"))
            warning = pr_meta.get("warning")

        return {
            "changed": True,
            "sha": sha,
            "pr_url": pr_url,
            "url": pr_url,
            "auto_merge": auto_merge,
            "pushed": pushed,
            "warning": warning,
        }
    finally:
        shutil.rmtree(before_dir, ignore_errors=True)
        if worktree is not None:
            _cleanup_worktree(runner, root, worktree)


def _cleanup_worktree(runner: Runner, root: Path, worktree: Path) -> None:
    """Best-effort cleanup that preserves the publish result or original error."""

    def cleanup(*args: str) -> subprocess.CompletedProcess | None:
        try:
            return _git(runner, root, *args, timeout=FEED_WORKTREE_TIMEOUT_SEC)
        except Exception as exc:
            LOG.warning("Feed worktree cleanup (git %s) failed: %s", " ".join(args), exc)
            return None

    remove = cleanup("worktree", "remove", "--force", str(worktree))
    try:
        shutil.rmtree(worktree.parent, ignore_errors=True)
    except Exception as exc:
        LOG.warning("Could not remove temporary feed directory: %s", exc)
    if remove is None or remove.returncode != 0:
        # Best-effort: prune leftovers so the next Publish is not blocked.
        cleanup("worktree", "prune")
    # Drop the local sticky branch name created by checkout -B in the worktree.
    cleanup("branch", "-D", STICKY_BRANCH)
