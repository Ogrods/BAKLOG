"""Regression tests for library removal, personal saves, and EA refreshes."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import auth.manager as manager
from auth import secrets as secrets_mod
from fetchers import _base, fetch_ea
from shared import catalog_sync, personal_lock, server_auth_routes, server_personal
from tests.test_library_review_ea import ea as ea  # noqa: F401

KEY = _base.DROPPED_IDS_KEY


@pytest.fixture()
def env(tmp_path, monkeypatch):
    personal = tmp_path / "data" / "personal.json"
    personal.parent.mkdir()
    monkeypatch.setattr(_base, "personal_path", lambda: personal)
    monkeypatch.setattr(server_personal, "personal_path", lambda: personal)
    monkeypatch.setattr(server_personal, "personal_dir", lambda: personal.parent)
    monkeypatch.setattr(server_personal, "personal_backup_dir", lambda: personal.parent / "backups")
    monkeypatch.setattr(server_personal, "_rebind_after_save", lambda: None)
    catalog_sync.reset("fetch")
    _base._pending_local.value = None
    _base._pending_local.prefiltered = []

    def set_personal(data):
        personal.write_text(json.dumps({"personal": data}), encoding="utf-8")

    set_personal({KEY: {"gog": ["2", "3"]}})
    yield SimpleNamespace(personal=personal, catalog=tmp_path / "games_gog.json", set=set_personal)
    _base._pending_local.value = None
    _base._pending_local.prefiltered = []
    catalog_sync.reset()


def row(i, **kw):
    return {"id": i, "store": "gog", "name": f"Game {i}", **kw}


@pytest.mark.parametrize("payload", [
    {"personal": {}, "base_dropped_ids": {}},
    {"personal": {"__migrated_v3": True}, "base_dropped_ids": {}},
    {"personal": {}},
])
def test_empty_personal_save_cannot_erase_notes(env, payload):
    original = {"gog:1": {"notes": "keep this note"}, KEY: {"gog": ["2"]}}
    env.set(original)
    with pytest.raises(server_personal.PersonalEmptyOverwriteError):
        server_personal.save_personal_doc(payload)
    assert json.loads(env.personal.read_text(encoding="utf-8"))["personal"] == original


def test_nonempty_save_keeps_concurrent_removals_and_explicit_empty_is_allowed(env):
    env.set({"gog:1": {"notes": "note"}, KEY: {"gog": ["2"]}})
    saved = server_personal.save_personal_doc({
        "personal": {"gog:1": {"notes": "edited"}},
        "base_dropped_ids": {},
    })
    assert saved["personal"][KEY] == {"gog": ["2"]}
    assert saved["personal"]["gog:1"]["notes"] == "edited"
    cleared = server_personal.save_personal_doc(
        {"personal": {}, "base_dropped_ids": {}}, allow_empty=True
    )
    assert cleared["personal"][KEY] == {"gog": ["2"]}


@pytest.mark.parametrize("mode", ["single", "dual", "prefiltered", "prefiltered-no-carry", "incomplete"])
def test_undo_between_carry_forward_and_write_restores_game(env, mode):
    previous = [row("1"), row("2"), row("3")]
    env.catalog.write_text(json.dumps({"store": "gog", "game_count": 3, "games": previous}), encoding="utf-8")
    existing = _base.load_existing_games(env.catalog)
    fresh = [row("1")]
    kwargs = {}
    games = list(fresh)
    if mode == "dual":
        kwargs["current_rows"] = fresh
        games += [previous[1], previous[2]]
    elif mode.startswith("prefiltered"):
        _base.filter_user_dropped_rows(previous[1:], key_fn=_base.row_key_by_id)
        kwargs["current_rows"] = fresh
        if mode.endswith("no-carry"):
            kwargs["no_carry"] = True
    elif mode == "incomplete":
        kwargs["preserve_missing"] = True

    out = _base.apply_carry_forward(games, existing, key_fn=_base.row_key_by_id, **kwargs)
    assert [r["id"] for r in out] == ["1"]

    # Undo one removal while an enrichment run updates the same catalog.
    env.set({KEY: {"gog": ["3"]}})
    concurrent = [row("1"), row("2", hltb_main_hours=12), row("3"), row("4")]
    env.catalog.write_text(json.dumps({"store": "gog", "game_count": 4, "games": concurrent}), encoding="utf-8")

    _base.write_catalog_text(
        env.catalog, json.dumps({"store": "gog", "game_count": len(out), "games": out})
    )
    saved = json.loads(env.catalog.read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in saved["games"]}
    assert set(by_id) == {"1", "2", "4"}
    assert len(saved["games"]) == 3
    assert saved["game_count"] == 3
    assert by_id["2"]["hltb_main_hours"] == 12
    if mode in ("dual", "prefiltered", "prefiltered-no-carry", "incomplete"):
        assert not by_id["2"].get("stale")
    else:
        assert by_id["2"]["stale"] is True


def test_undo_does_not_duplicate_fresh_or_concurrently_restored_game(env):
    previous = [row("2"), row("3")]
    env.catalog.write_text(json.dumps({"games": previous}), encoding="utf-8")
    existing = _base.load_existing_games(env.catalog)
    fresh = [row("2", name="Fresh game")]
    out = _base.apply_carry_forward(fresh, existing, key_fn=_base.row_key_by_id)
    env.set({KEY: {}})
    _base.write_games_json(env.catalog, store="gog", games=out)
    saved = json.loads(env.catalog.read_text(encoding="utf-8"))["games"]
    assert sorted(r["id"] for r in saved) == ["2", "3"]
    assert next(r for r in saved if r["id"] == "2")["name"] == "Fresh game"


def test_rebuild_does_not_restore_pruned_previous_games(env):
    out = _base.apply_carry_forward(
        [row("1")], [row("2")], key_fn=_base.row_key_by_id, no_carry=True
    )
    env.set({KEY: {}})
    _base.write_games_json(env.catalog, store="gog", games=out)
    saved = json.loads(env.catalog.read_text(encoding="utf-8"))["games"]
    assert [r["id"] for r in saved] == ["1"]


def test_ea_commit_locks_personal_data_before_credentials(ea, tmp_path, monkeypatch):
    personal = tmp_path / "personal.json"
    personal.write_text(json.dumps({"personal": {}}), encoding="utf-8")
    events = []
    real_guard = fetch_ea.ea_connection_guard

    @contextmanager
    def guard(generation):
        with real_guard(generation) as current:
            events.append(("secrets", bool(personal_lock._held)))
            yield current

    monkeypatch.setattr(fetch_ea, "ea_connection_guard", guard)
    assert fetch_ea.main() == 0
    assert events == [("secrets", True)]
    assert not personal_lock._held


def test_ea_commit_waits_for_personal_save_without_holding_credentials(ea, tmp_path):
    personal = tmp_path / "personal.json"
    personal.write_text(json.dumps({"personal": {}}), encoding="utf-8")
    holding = threading.Event()
    release = threading.Event()
    fetched = threading.Event()

    def personal_save():
        with personal_lock.personal_file_lock(personal):
            holding.set()
            release.wait(10)
            secrets_mod.reset_cache()

    def during():
        t = threading.Thread(target=personal_save)
        t.start()
        threads.append(t)
        assert holding.wait(10)
        fetched.set()

    threads = []
    ea.hooks["during"] = during
    result = []
    runner = threading.Thread(target=lambda: result.append(fetch_ea.main()))
    runner.start()
    try:
        assert fetched.wait(10)
        runner.join(0.3)
        assert runner.is_alive()
        # A disconnect can still acquire the credential lock while EA waits.
        acquired = secrets_mod._lock.acquire(timeout=2)
        assert acquired
        if acquired:
            secrets_mod._lock.release()
    finally:
        release.set()
        runner.join(10)
        for t in threads:
            t.join(10)
    assert result == [0]


def test_ea_disconnect_does_not_cancel_refresh_started_after_reconnect(ea, monkeypatch):
    import server
    from shared.profile_paths import get_active_profile_id

    pid = get_active_profile_id()
    runs = [SimpleNamespace(id="old", key="ea", profile_id=pid)]
    cancelled = []
    monkeypatch.setattr(server, "MANAGER", SimpleNamespace(
        _in_flight_targets=lambda profile_id=None: [r for r in runs if r.profile_id == profile_id],
        cancel=lambda rid: cancelled.append(rid),
    ))
    monkeypatch.setattr(server, "_send_json", lambda *a, **k: None)

    def cleanup(_provider):
        manager.enable_local("ea")
        runs.append(SimpleNamespace(id="new", key="ea", profile_id=pid))

    monkeypatch.setattr(manager, "clear_browser_session", cleanup)
    server_auth_routes.handle_auth_disconnect(object(), "ea")
    assert cancelled == ["old"]
    assert not secrets_mod.get_provider_blob("ea").get("disabled")
