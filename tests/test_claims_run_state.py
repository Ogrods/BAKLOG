"""Interrupted claims runs survive shutdown and block publishing until rebuilt."""

from __future__ import annotations

import json
import subprocess
import threading
import time

import pytest

import server
from shared import claims_run_state, server_internal_routes
from shared.server_fetcher_registry import _DEFAULT_INTERNAL_JOBS


@pytest.fixture()
def claims_manager(run_manager, monkeypatch):
    monkeypatch.setattr(server, "INTERNAL_JOBS", dict(_DEFAULT_INTERNAL_JOBS))
    monkeypatch.setattr(server, "MANAGER", run_manager)
    return run_manager


def wait_final(run):
    deadline = time.time() + 5
    while time.time() < deadline:
        if run._finalized:
            # Finalization writes history after marking the run finalized.
            time.sleep(0.05)
            return
        time.sleep(0.01)
    pytest.fail("claims run did not finish")


def blocking_execute(manager, monkeypatch):
    started = threading.Event()

    def execute(run):
        run.status = "running"
        run.started_at = time.time()
        started.set()
        deadline = time.time() + 5
        while not run.cancelled and time.time() < deadline:
            time.sleep(0.01)
        run.status = "cancelled"
        run.exit_code = -1

    monkeypatch.setattr(manager, "_execute", execute)
    return started


def finish_with(manager, monkeypatch, status="done"):
    def execute(run):
        run.started_at = time.time()
        run.status = status
        run.exit_code = 0 if status == "done" else 1

    monkeypatch.setattr(manager, "_execute", execute)


def history(manager):
    path = manager._runs_dir / "history.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def test_graceful_shutdown_records_interrupted_build(claims_manager, monkeypatch):
    mgr = claims_manager
    started = blocking_execute(mgr, monkeypatch)
    run = mgr.submit_internal("buildClaims")
    assert started.wait(5)

    status = mgr.claims_status()
    assert status["sync_blocked"] and status["publish_blocked"]
    mgr.shutdown()

    entries = [h for h in history(mgr) if h["id"] == run.id]
    assert len(entries) == 1
    assert entries[0]["interrupted"] is True
    status = mgr.claims_status()
    assert status["interrupted"][0]["key"] == "buildClaims"
    with pytest.raises(claims_run_state.ClaimsRunStateError, match="interrupted"):
        with mgr.claims_publish_guard():
            pass


def test_abrupt_stop_is_recovered_on_startup(claims_manager, monkeypatch):
    mgr = claims_manager
    run = server.Run("buildClaims", runs_dir=mgr._runs_dir, internal=True)
    claims_run_state.start(mgr, run)
    (mgr._runs_dir / "active.json").write_text(
        json.dumps({"runs": [{"id": run.id, "pid": 0, "key": run.key, "label": run.label}]}),
        encoding="utf-8",
    )

    mgr._reap_orphan_processes()
    mgr._reap_orphan_processes()

    entries = [h for h in history(mgr) if h["id"] == run.id]
    assert len(entries) == 1
    assert entries[0]["interrupted"] is True
    assert mgr.claims_status()["publish_blocked"]

    finish_with(mgr, monkeypatch, "failed")
    wait_final(mgr.submit_internal("buildClaims"))
    assert mgr.claims_status()["publish_blocked"]

    finish_with(mgr, monkeypatch, "done")
    wait_final(mgr.submit_internal("buildClaims", ["--dry-run"]))
    assert mgr.claims_status()["publish_blocked"]

    wait_final(mgr.submit_internal("claimSources"))
    assert mgr.claims_status()["publish_blocked"]

    wait_final(mgr.submit_internal("buildClaims"))
    status = mgr.claims_status()
    assert status["interrupted"] == []
    assert status["publish_blocked"] is None


class Handler:
    path = "/api/internal/free-claims"


@pytest.mark.parametrize("key", ["buildClaims", "claimSources"])
def test_admin_sync_and_publish_blocked_while_claims_run(claims_manager, monkeypatch, key):
    from shared import claims_feed_publish, claims_sync

    mgr = claims_manager
    started = blocking_execute(mgr, monkeypatch)
    run = mgr.submit_internal(key)
    assert started.wait(5)
    responses = []
    monkeypatch.setattr(server, "_read_json_body", lambda handler: ({}, None))
    monkeypatch.setattr(
        server, "_send_json", lambda handler, status, body: responses.append((int(status), body))
    )

    def unexpected(*args, **kwargs):
        pytest.fail("blocked request must not sync or publish")

    monkeypatch.setattr(claims_sync, "sync_claims_decisions", unexpected)
    monkeypatch.setattr(claims_feed_publish, "publish_public_feed", unexpected)
    server_internal_routes.handle_internal_free_claims_sync(Handler())
    server_internal_routes.handle_internal_free_claims_dispatch(Handler())
    assert [status for status, _ in responses] == [409, 409]

    mgr.cancel(run.id)
    wait_final(run)


def test_publish_sync_validates_before_syncing(claims_manager, monkeypatch, tmp_path):
    from shared import claims_feed_publish, claims_sync

    calls = []
    responses = []
    monkeypatch.setattr(server, "data_root", lambda: tmp_path)
    monkeypatch.setattr(server, "_read_json_body", lambda handler: ({"for_publish": True}, None))
    monkeypatch.setattr(
        server, "_send_json", lambda handler, status, body: responses.append((int(status), body))
    )

    def reject(root):
        calls.append("validate")
        raise claims_sync.ClaimsSyncError("free-claims feed validation failed: bad")

    monkeypatch.setattr(claims_feed_publish, "validate_publish_candidate", reject)
    monkeypatch.setattr(
        claims_feed_publish, "_disable_open_feed_automerge", lambda *args: calls.append("disable")
    )
    monkeypatch.setattr(
        claims_sync, "sync_claims_decisions", lambda *args, **kwargs: calls.append("sync") or {}
    )
    server_internal_routes.handle_internal_free_claims_sync(Handler())
    assert calls == ["validate", "disable"]
    assert responses[-1][0] == 409

    calls.clear()
    monkeypatch.setattr(claims_feed_publish, "validate_publish_candidate", lambda root: calls.append("validate"))
    server_internal_routes.handle_internal_free_claims_sync(Handler())
    assert calls == ["validate", "sync"]
    assert responses[-1][0] == 200


@pytest.mark.parametrize(
    "exc",
    [
        OSError("git not found"),
        subprocess.TimeoutExpired(cmd=["git", "ls-files", "--unmerged"], timeout=60),
    ],
)
def test_build_submit_reports_git_startup_failures(claims_manager, monkeypatch, tmp_path, exc):
    from shared import claims_sync

    responses = []
    monkeypatch.setattr(server, "data_root", lambda: tmp_path)
    monkeypatch.setattr(server, "_read_json_body", lambda handler: ({}, None))
    monkeypatch.setattr(
        server, "_send_json", lambda handler, status, body: responses.append((int(status), body))
    )

    def boom(_root):
        raise exc

    def unexpected(*_args, **_kwargs):
        pytest.fail("build must stay blocked when clone readiness cannot run git")

    monkeypatch.setattr(claims_sync, "assert_claims_clone_ready", boom)
    monkeypatch.setattr(claims_manager, "submit_internal", unexpected)
    server_internal_routes.handle_internal_submit(Handler(), "buildClaims")
    assert responses[-1][0] == 502
    assert responses[-1][1]["ok"] is False
    assert str(exc) in responses[-1][1]["error"]


def test_publishing_prevents_starting_claims_job(claims_manager):
    mgr = claims_manager
    with mgr.claims_publish_guard():
        with pytest.raises(ValueError, match="being synced or published"):
            mgr.submit_internal("buildClaims")


def test_failed_journal_finalization_is_retried(claims_manager, monkeypatch):
    mgr = claims_manager
    original = claims_run_state._write
    state = {"fail": True}

    def write(manager, doc):
        if state["fail"] and not doc["active"]:
            raise OSError("disk unavailable")
        return original(manager, doc)

    monkeypatch.setattr(claims_run_state, "_write", write)
    finish_with(mgr, monkeypatch, "done")
    run = mgr.submit_internal("buildClaims")
    wait_final(run)
    assert mgr.claims_status()["publish_blocked"]

    state["fail"] = False
    status = mgr.claims_status()
    assert status["publish_blocked"] is None
    assert status["interrupted"] == []


def test_failed_build_blocks_publishing_until_rebuild(claims_manager, monkeypatch):
    mgr = claims_manager
    finish_with(mgr, monkeypatch, "failed")
    wait_final(mgr.submit_internal("buildClaims"))
    assert mgr.claims_status()["publish_blocked"]

    finish_with(mgr, monkeypatch, "done")
    wait_final(mgr.submit_internal("buildClaims"))
    assert mgr.claims_status()["publish_blocked"] is None
