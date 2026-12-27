"""Shared pytest fixtures: leak detection and RunManager teardown."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
import warnings
from pathlib import Path

import pytest

import server
from shared import profile_paths, supabase_auth
from shared.subprocess_guard import child_pids_of, terminate_pid_tree

_RUN_MANAGER_THREAD_PREFIXES = ("run-worker", "run-watchdog", "run-kill", "run-launch-")
_FOREVER_LOOP_THREAD_NAMES = ("baklog-idle-watchdog", "cloud-mirror-flush")


def pytest_configure(config: pytest.Config) -> None:
    """Time canary: shift the wall clock forward for the whole session.

    In-process (time-machine) rather than libfaketime, which breaks time.sleep on
    Linux. Monotonic clocks, sleeps and file mtimes stay real; tests that compare
    mtimes against time.time() carry the ``real_clock`` marker and are deselected.
    """
    days = os.environ.get("BAKLOG_CLOCK_OFFSET_DAYS", "").strip()
    if not days:
        return
    from datetime import UTC, datetime, timedelta

    import time_machine

    target = datetime.now(UTC) + timedelta(days=float(days))
    config._baklog_clock_shift = time_machine.travel(target, tick=True)
    config._baklog_clock_shift.start()


@pytest.fixture(autouse=True, scope="session")
def _protect_real_profile_store() -> None:
    """Safety net: never let a test that forgot to isolate `profile_paths` mutate
    the developer's real `profiles/` store.

    A test that calls `create_profile`/`set_active_profile` without monkeypatching
    `profile_paths.INDEX_FILE`/`PROFILES_DIR` (e.g. a new test before its isolation
    fixture is wired) would otherwise write straight into the real index and leak
    `work`/`play` dirs. We snapshot the real index + profile dir names at session
    start and restore them at session end, removing any test-created dirs.
    """
    real_index = profile_paths.INDEX_FILE
    real_profiles_dir = profile_paths.PROFILES_DIR
    index_bytes = real_index.read_bytes() if real_index.is_file() else None
    baseline_dirs = (
        {p.name for p in real_profiles_dir.iterdir() if p.is_dir()}
        if real_profiles_dir.is_dir()
        else set()
    )
    yield
    if real_profiles_dir.is_dir():
        for child in list(real_profiles_dir.iterdir()):
            if child.is_dir() and child.name not in baseline_dirs:
                import shutil

                warnings.warn(
                    f"test leaked profile dir into real store: {child.name!r}; removing",
                    stacklevel=2,
                )
                shutil.rmtree(child, ignore_errors=True)
    if index_bytes is not None and real_index.is_file():
        if real_index.read_bytes() != index_bytes:
            warnings.warn(
                "test mutated the real profiles/index.json; restoring snapshot",
                stacklevel=2,
            )
            real_index.write_bytes(index_bytes)


@pytest.fixture(autouse=True)
def _stub_os_keyring_on_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    """macOS CI can hang on blocking keychain prompts; use an in-memory stub."""
    if sys.platform != "darwin":
        return
    store: dict[tuple[str, str], str] = {}

    class _KeyringErrors:
        class KeyringError(Exception):
            pass

        class PasswordDeleteError(KeyringError):
            pass

    class _FakeKeyring:
        errors = _KeyringErrors()

        @staticmethod
        def get_password(service: str, account: str) -> str | None:
            return store.get((service, account))

        @staticmethod
        def set_password(service: str, account: str, password: str) -> None:
            store[(service, account)] = password

        @staticmethod
        def delete_password(service: str, account: str) -> None:
            store.pop((service, account), None)

    monkeypatch.setitem(sys.modules, "keyring", _FakeKeyring())


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _run_manager_threads() -> list[threading.Thread]:
    return [
        t
        for t in threading.enumerate()
        if t.name.startswith(_RUN_MANAGER_THREAD_PREFIXES)
        and t.is_alive()
    ]


def _cleanup_leaks(
    *,
    baseline_threads: set[str],
    baseline_children: set[int],
) -> None:
    leaked_threads = [
        t
        for t in _run_manager_threads()
        if t.name not in baseline_threads
    ]
    for t in leaked_threads:
        warnings.warn(
            f"leaked RunManager thread after test: {t.name!r} (daemon={t.daemon})",
            stacklevel=2,
        )

    leftover_children = child_pids_of() - baseline_children
    for pid in sorted(leftover_children):
        warnings.warn(f"leaked child process after test: pid={pid}", stacklevel=2)
        terminate_pid_tree(pid)


@pytest.fixture(autouse=True)
def _default_supabase_auth_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """server.py loads .env at import; keep auth disabled unless a test opts in."""
    monkeypatch.delenv("BAKLOG_SUPABASE_URL", raising=False)
    monkeypatch.delenv("BAKLOG_SUPABASE_ANON_KEY", raising=False)
    monkeypatch.delenv("BAKLOG_SUPABASE_JWT_SECRET", raising=False)
    monkeypatch.delenv("BAKLOG_AUTH_DISABLED", raising=False)
    # Dev .env often sets these; tests assume the default profile + no local switcher.
    monkeypatch.delenv("BAKLOG_LOCAL_PROFILES", raising=False)
    monkeypatch.delenv("BAKLOG_PROFILE", raising=False)
    monkeypatch.delenv("BAKLOG_PLAN", raising=False)
    supabase_auth.reset_jwks_client_for_tests()


@pytest.fixture(autouse=True)
def _no_internal_claims_store(monkeypatch: pytest.MonkeyPatch, tmp_path_factory) -> None:
    """Keep claim builds off the developer's sibling baklog-internal clone."""
    from shared import claims_paths

    monkeypatch.setenv(
        claims_paths.INTERNAL_REPO_ENV, str(tmp_path_factory.getbasetemp() / "no-internal-repo")
    )
    monkeypatch.delenv(claims_paths.APPROVED_ENV, raising=False)
    monkeypatch.delenv(claims_paths.AUTO_DECISIONS_ENV, raising=False)


@pytest.fixture(autouse=True)
def _isolate_claims_run_state(monkeypatch: pytest.MonkeyPatch, tmp_path_factory):
    """Keep the shared claims journal out of the developer's profile store."""
    from shared import claims_run_state

    original = claims_run_state.path_for
    isolated = tmp_path_factory.getbasetemp() / f"claims-state-{uuid.uuid4().hex}.json"

    def _path(manager):
        if getattr(manager, "_claims_state_dir", None) is not None:
            return original(manager)
        return isolated

    monkeypatch.setattr(claims_run_state, "path_for", _path)


@pytest.fixture(autouse=True)
def _reset_auth_sessions():
    """Isolate the browser sign-in registry between tests.

    `auth.manager` tracks in-flight CDP sign-ins in a module-global
    `_active_sessions` dict. `start_browser_auth` registers a session, and its
    worker thread only clears it via `session.finish()` in a `finally` block
    that runs after `mark_connected` fires. Tests that start a session and wait
    on `mark_connected` (e.g. `test_auth_manager_profile.py`) can return before
    that daemon thread reaches `finish()`, leaving an "active" session behind.
    A later `POST /api/profiles/active` then sees `has_active_sessions()` True
    and returns 409 instead of switching - the source of the flaky Windows
    failures in `test_profile_pin`/`test_csrf_profiles`/`test_profile_switch_cancel`.
    Clearing the registry around each test guarantees a clean precondition.
    """
    try:
        from auth import manager as auth_manager
    except Exception:
        yield
        return
    with auth_manager._sessions_lock:
        auth_manager._active_sessions.clear()
    yield
    with auth_manager._sessions_lock:
        auth_manager._active_sessions.clear()


def _forever_loop_threads() -> set[threading.Thread]:
    return {
        t
        for t in threading.enumerate()
        if t.name in _FOREVER_LOOP_THREAD_NAMES and t.is_alive()
    }


def _fail_on_leaked_loop_threads(baseline: set[threading.Thread]) -> None:
    """Background loops that never exit spin on any later test's patched sleep."""
    leaked = _forever_loop_threads() - baseline
    for t in leaked:
        t.join(timeout=0.5)
    still = sorted(t.name for t in leaked if t.is_alive())
    if still:
        pytest.fail(
            f"test leaked background loop thread(s) {still}; pass a stop_event "
            "and set it on teardown",
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _detect_thread_and_child_leaks(request: pytest.FixtureRequest):
    if request.node.get_closest_marker("no_leak_check"):
        yield
        return
    baseline_threads = {t.name for t in _run_manager_threads()}
    baseline_loops = _forever_loop_threads()
    baseline_children = child_pids_of()
    yield
    _fail_on_leaked_loop_threads(baseline_loops)

    def _suspected_leak() -> tuple[set[int], list[threading.Thread]]:
        threads = [
            t for t in _run_manager_threads() if t.name not in baseline_threads
        ]
        children = {p for p in child_pids_of() if _pid_alive(p)} - baseline_children
        return children, threads

    # Fast path: skip the settle-sleep unless a leak is actually suspected.
    leaked_threads = [
        t for t in _run_manager_threads() if t.name not in baseline_threads
    ]
    if not leaked_threads:
        leftover_children = {p for p in child_pids_of() if _pid_alive(p)} - baseline_children
        if not leftover_children:
            return
    # Brief grace period, then re-check before warning/cleaning.
    time.sleep(0.25)
    leftover_children, leaked_threads = _suspected_leak()
    if not leftover_children and not leaked_threads:
        return
    _cleanup_leaks(
        baseline_threads=baseline_threads,
        baseline_children=baseline_children,
    )


@pytest.fixture()
def run_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolated RunManager with guaranteed teardown."""
    runs_dir = tmp_path / "runs"
    def _runs_dir_fn(*, profile_id=None):
        return runs_dir

    monkeypatch.setattr("shared.profile_paths.runs_dir", _runs_dir_fn)
    monkeypatch.setattr(server, "runs_dir", _runs_dir_fn)
    monkeypatch.setattr(server, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(server, "ACTIVE_RUNS_FILE", runs_dir / "active.json")
    monkeypatch.setattr(server, "RUN_HISTORY_FILE", runs_dir / "history.json")
    monkeypatch.setattr(server, "QUEUE_FILE", runs_dir / "queue.json")
    mgr = server.RunManager(runs_dir=runs_dir, enable_watchdog=False)
    try:
        yield mgr
    finally:
        try:
            mgr.force_reset()
        except Exception:
            pass
        try:
            mgr.shutdown()
        except Exception:
            pass
        mgr.join_threads(timeout=5.0)


@pytest.mark.no_leak_check
def test_leak_detector_cleans_stray_thread():
    """Self-check: leak cleanup warns on a deliberate RunManager-named thread."""
    started = threading.Event()

    def _block() -> None:
        started.set()
        time.sleep(30)

    t = threading.Thread(
        target=_block, name="run-launch-leak-selfcheck", daemon=True
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        t.start()
        assert started.wait(timeout=2.0)
        _cleanup_leaks(baseline_threads=set(), baseline_children=set())
    assert any(
        "leaked RunManager thread" in str(w.message) for w in caught
    )


@pytest.mark.no_leak_check
def test_leak_detector_cleans_child_process():
    """Self-check: leak cleanup kills and warns on a stray child process."""
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _cleanup_leaks(baseline_threads=set(), baseline_children=set())
        assert any("leaked child process" in str(w.message) for w in caught)
    finally:
        if proc.poll() is None:
            terminate_pid_tree(proc.pid)
        proc.wait(timeout=5)
