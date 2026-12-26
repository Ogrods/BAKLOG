"""Background scheduling against the real manifest and per-profile connections."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import pytest

import scheduler as sched
from auth import secrets
from auth.registry import PROVIDERS
from fetchers.registry import WISHLIST_JSON_BY_KEY
from shared import profile_paths
from shared.server_fetcher_registry import _load_fetchers, _missing_requirements


class Manager:
    def __init__(self):
        self.submitted: list[str] = []
        self.history: list[dict] = []

    def snapshot(self):
        return {"active": None, "queue": [], "history": list(self.history)}

    def submit(self, key, refresh=False):
        self.submitted.append(key)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    prof = tmp_path / "profiles"
    for pid in ("alpha", "beta"):
        (prof / pid).mkdir(parents=True)
    monkeypatch.setattr(profile_paths, "ROOT", tmp_path)
    monkeypatch.setattr(profile_paths, "PROFILES_DIR", prof)
    monkeypatch.setattr(profile_paths, "INDEX_FILE", prof / "index.json")
    active = {"id": "alpha"}

    def set_active(pid):
        active["id"] = pid
        profile_paths.INDEX_FILE.write_text(json.dumps({"active": pid}), encoding="utf-8")

    set_active("alpha")
    monkeypatch.setattr(sched, "get_active_profile_id", lambda: active["id"])
    monkeypatch.setattr(profile_paths, "get_active_profile_id", lambda **kw: active["id"])
    import auth.manager as am

    monkeypatch.setattr(am, "get_active_profile_id", lambda: active["id"])
    monkeypatch.setattr(secrets, "get_active_profile_id", lambda: active["id"])
    for name in ("AUTH_DIR", "SECRETS_FILE", "MASTER_KEY_FILE", "PROFILE_ID_OVERRIDE"):
        monkeypatch.setattr(secrets, name, None)
    stores: dict[str, dict] = {"alpha": {}, "beta": {}}

    def blob(provider):
        pid = secrets.PROFILE_ID_OVERRIDE or active["id"]
        return dict(stores.get(pid, {}).get(provider, {}))

    monkeypatch.setattr(am, "get_provider_blob", blob)
    monkeypatch.setattr(secrets, "get_provider_blob", blob)
    for spec in PROVIDERS.values():
        for k in spec.env_keys:
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("auth.connection_probe.probe_due", lambda *a, **k: False)
    monkeypatch.setattr(sched, "_alerts_enabled", lambda _pid: False)
    monkeypatch.setattr(sched, "_scan_alerts", lambda _pid: None)

    def connect(provider, pid=None, **extra):
        pid = pid or active["id"]
        data = {"status": "connected"}
        for k in PROVIDERS[provider].env_keys:
            data[k] = "test-credential"
        data.update(extra)
        stores[pid][provider] = data

    mgr = Manager()
    fetchers = _load_fetchers()

    def make(keys=None):
        selected = fetchers if keys is None else {k: fetchers[k] for k in keys}
        return sched.BackgroundScheduler(
            manager=mgr,
            fetchers=selected,
            missing_requirements=_missing_requirements,
            is_pro_fn=lambda: True,
        )

    return {
        "connect": connect,
        "stores": stores,
        "mgr": mgr,
        "make": make,
        "set_active": set_active,
        "fetchers": fetchers,
        "now": time.time(),
    }


def test_unconnected_profile_schedules_nothing(env, monkeypatch):
    monkeypatch.setattr(sched, "_alerts_enabled", lambda _pid: True)
    s = env["make"]()
    now = env["now"]
    # Free claims are public and need no store connection.
    picked = [s.tick(now=now + i * 3600) for i in range(3)]
    assert [k for k in picked if k is not None] == ["claims"]


def test_connections_are_scoped_to_each_profile(env):
    env["connect"]("xbox_wishlist", "alpha")
    s = env["make"](["wishlistXbox", "wishlistEpic", "humble"])
    now = env["now"]
    env["set_active"]("beta")
    assert s.tick(now=now) is None
    env["set_active"]("alpha")
    assert s.tick(now=now) == "wishlistXbox"


def test_disconnected_store_is_not_refreshed(env):
    env["connect"]("steam")
    env["stores"]["alpha"].pop("steam")
    s = env["make"](["steam", "wishlistSteam"])
    assert s.tick(now=env["now"]) is None


def test_real_manifest_auto_fetch_flags(env):
    from fetchers.registry import manifest_entries

    entries = {e["key"]: e for e in manifest_entries()}
    for key, entry in entries.items():
        assert env["fetchers"][key].get("autoFetch", True) == entry.get("autoFetch", True)
    for provider in ("gog", "amazon", "amazon_web", "ea", "humble"):
        env["connect"](provider)
    s = env["make"](["gog", "amazon", "ea", "wishlistHumble"])
    assert s.tick(now=env["now"]) is None


@pytest.mark.parametrize("exit_code", [0, 1, 2, 3, -1])
def test_attempt_without_catalog_is_not_repeated_next_window(env, exit_code):
    env["connect"]("xbox_wishlist")
    s = env["make"](["wishlistXbox"])
    now = env["now"]
    assert s.tick(now=now) == "wishlistXbox"
    env["mgr"].history.insert(
        0,
        {
            "id": "run1",
            "key": "wishlistXbox",
            "profile_id": "alpha",
            "status": "done" if exit_code == 0 else "failed",
            "exit_code": exit_code,
            "started_at": now,
            "ended_at": now + 10,
        },
    )
    # Restarting the scheduler must not forget the attempt.
    s2 = env["make"](["wishlistXbox"])
    assert s2.tick(now=now + sched.DEFAULT_STAGGER_SEC + 60) is None
    assert env["mgr"].submitted == ["wishlistXbox"]
    assert s2.tick(now=now + 25 * 3600) == "wishlistXbox"


def test_repeated_failures_increase_backoff(env):
    env["connect"]("xbox_wishlist")
    s = env["make"](["wishlistXbox"])
    now = env["now"]

    def fail(i, t):
        env["mgr"].history.insert(
            0,
            {
                "id": f"r{i}",
                "key": "wishlistXbox",
                "profile_id": "alpha",
                "status": "failed",
                "exit_code": 1,
                "started_at": t,
                "ended_at": t + 1,
            },
        )

    assert s.tick(now=now) == "wishlistXbox"
    fail(1, now)
    t2 = now + 2 * 3600
    assert s.tick(now=t2) == "wishlistXbox"
    fail(2, t2)
    assert s.tick(now=t2 + 2 * 3600) is None
    assert s.tick(now=t2 + 25 * 3600) == "wishlistXbox"


def test_auth_cooldown_only_affects_its_profile(env):
    env["connect"]("xbox_wishlist", "alpha")
    env["connect"]("xbox_wishlist", "beta")
    now = env["now"]
    env["mgr"].history.append(
        {
            "key": "wishlistXbox",
            "profile_id": "alpha",
            "failure_kind": "auth",
            "exit_code": 4,
            "status": "failed",
            "ended_at": now - 60,
        }
    )
    s = env["make"](["wishlistXbox"])
    assert s.tick(now=now) is None
    env["set_active"]("beta")
    assert s.tick(now=now) == "wishlistXbox"


@pytest.mark.parametrize(
    ("key", "provider"),
    [
        ("steam", "steam"),
        ("wishlistSteam", "steam"),
        ("wishlistXbox", "xbox_wishlist"),
        ("wishlistEpic", "epic_wishlist"),
        ("wishlistNintendo", "nintendo_wishlist"),
        ("wishlistUbisoft", "ubisoft"),
        ("humble", "humble"),
    ],
)
def test_connected_stale_store_refreshes_normally(env, key, provider):
    env["connect"](provider)
    spec = env["fetchers"][key]
    filename = WISHLIST_JSON_BY_KEY.get(key) or f"games_{spec['metaKey']}.json"
    path = profile_paths.catalog_path(filename, profile_id="alpha")
    now = env["now"]

    def write(ts):
        path.write_text(
            json.dumps({"fetched_at": datetime.fromtimestamp(ts, UTC).isoformat(), "games": []}),
            encoding="utf-8",
        )

    s = env["make"]([key])
    write(now - 25 * 3600)
    assert s.tick(now=now) == key
    write(now + 5)
    env["mgr"].history.insert(
        0,
        {
            "id": "ok",
            "key": key,
            "profile_id": "alpha",
            "status": "done",
            "exit_code": 0,
            "started_at": now,
            "ended_at": now + 5,
        },
    )
    assert s.tick(now=now + 3600) is None
    assert s.tick(now=now + 24 * 3600 + 10) == key


def test_alert_refresh_skips_unconnected_console_wishlist(env, monkeypatch):
    monkeypatch.setattr(sched, "_alerts_enabled", lambda _pid: True)
    s = env["make"](["wishlistXbox"])
    now = env["now"]
    assert s.tick(now=now) is None
    env["connect"]("xbox_wishlist")
    assert s.tick(now=now + 1) == "wishlistXbox"
