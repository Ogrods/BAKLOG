"""EA disconnects and reconnects invalidate older fetches and credential updates."""

from __future__ import annotations

import json
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

import auth.manager as manager
import clients.ea_session as ea_session
from auth import secrets as secrets_mod
from fetchers import _base, fetch_ea
from shared import server_auth_routes


@pytest.fixture()
def ea(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets_mod, "AUTH_DIR", tmp_path)
    monkeypatch.setattr(secrets_mod, "SECRETS_FILE", tmp_path / "secrets.bin")
    monkeypatch.setattr(secrets_mod, "MASTER_KEY_FILE", tmp_path / ".master_key")
    monkeypatch.setattr(secrets_mod, "PROFILE_ID_OVERRIDE", "test-profile")
    monkeypatch.setattr(secrets_mod, "_load_keyring_key", lambda: None)
    monkeypatch.setattr(secrets_mod, "_save_keyring_key", lambda key: False)
    monkeypatch.setattr(manager, "_clear_probe_strike", lambda *_a: None)
    monkeypatch.setattr(manager, "clear_browser_session", lambda _p: None)
    monkeypatch.setattr(manager, "_with_profile_secrets", lambda _p: nullcontext())
    secrets_mod.reset_cache()
    secrets_mod.set_master_password_override(None)

    catalog = tmp_path / "games_ea.json"
    catalog.write_text(
        json.dumps({"store": "ea", "games": [{"store": "ea", "id": "new", "name": "New Account Game"}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(_base, "resolve_catalog_path", lambda p: catalog)
    monkeypatch.setattr(_base, "personal_path", lambda: tmp_path / "personal.json")
    monkeypatch.setattr(fetch_ea, "catalog_file", lambda p: catalog)
    monkeypatch.setattr(fetch_ea, "load_dotenv", lambda *a, **k: None)

    tokens = {"current": "old-token"}

    def extract():
        return tokens["current"], {}

    monkeypatch.setattr(fetch_ea, "extract_ea_desktop_token", extract)
    monkeypatch.setattr(ea_session, "extract_ea_desktop_token", extract)
    monkeypatch.setattr(fetch_ea, "juno_account_key", lambda t: t)
    monkeypatch.setattr(ea_session, "juno_account_key", lambda t: t)
    monkeypatch.setattr(fetch_ea, "run_with_heartbeat", lambda fn, *a, **k: fn())
    monkeypatch.setattr(sys, "argv", ["fetch_ea", "--skip-hltb", "--allow-drift"])

    hooks = {"during": lambda: None}

    class Client:
        def __init__(self, token):
            self.token = token

        def get_owned_games(self):
            hooks["during"]()
            return [{
                "originOfferId": "old",
                "product": {
                    "name": "Old Account Game",
                    "baseItem": {"gameType": "GAME"},
                    "gameProductUser": {"ownershipMethods": ["PURCHASE"]},
                },
            }]

        def get_play_times(self, _slugs):
            return []

    monkeypatch.setattr(fetch_ea, "EaClient", Client)
    monkeypatch.setattr(fetch_ea, "_should_include", lambda item: True)
    manager.enable_local("ea")

    def reconnect():
        manager.disconnect("ea")
        tokens["current"] = "new-token"
        manager.enable_local("ea")

    yield SimpleNamespace(catalog=catalog, hooks=hooks, reconnect=reconnect, tokens=tokens)
    secrets_mod.reset_cache()


def test_old_ea_fetch_cannot_overwrite_reconnected_account(ea):
    ea.hooks["during"] = ea.reconnect
    code = fetch_ea.main()
    assert code != 0
    blob = secrets_mod.get_provider_blob("ea")
    assert blob["EA_BEARER_TOKEN"] == "new-token"
    assert blob["EA_JUNO_SUB"] == "new-token"
    games = json.loads(ea.catalog.read_text(encoding="utf-8"))["games"]
    assert [g["id"] for g in games] == ["new"]


def test_old_ea_auth_error_does_not_invalidate_reconnected_account(ea):
    def fail():
        ea.reconnect()
        raise fetch_ea.EaAuthError("EA GraphQL unauthorized (401)")

    ea.hooks["during"] = fail
    fetch_ea.main()
    blob = secrets_mod.get_provider_blob("ea")
    assert blob["status"] == "connected"
    assert blob["EA_BEARER_TOKEN"] == "new-token"


def test_ea_fetch_succeeds_without_connection_change(ea):
    assert fetch_ea.main() == 0
    assert secrets_mod.get_provider_blob("ea")["EA_BEARER_TOKEN"] == "old-token"


def test_disconnect_route_cancels_only_current_profile_ea_runs(ea, monkeypatch):
    import server
    from shared.profile_paths import get_active_profile_id

    pid = get_active_profile_id()
    runs = [
        SimpleNamespace(id="ea-run", key="ea", profile_id=pid),
        SimpleNamespace(id="steam-run", key="steam", profile_id=pid),
        SimpleNamespace(id="other-ea", key="ea", profile_id="another-profile"),
    ]
    cancelled = []
    fake = SimpleNamespace(
        _in_flight_targets=lambda profile_id=None: [
            r for r in runs if profile_id is None or r.profile_id == profile_id
        ],
        cancel=lambda rid: (cancelled.append(rid), (None, None))[1],
    )
    monkeypatch.setattr(server, "MANAGER", fake)
    responses = []
    monkeypatch.setattr(server, "_send_json", lambda *a, **k: responses.append(a))
    server_auth_routes.handle_auth_disconnect(object(), "ea")
    assert responses
    assert cancelled == ["ea-run"]
    assert secrets_mod.get_provider_blob("ea")["disabled"] is True


@pytest.mark.parametrize("provider", ["ea", "steam"])
@pytest.mark.parametrize("action", ["mark_invalid", "mark_verified"])
def test_status_update_does_not_restore_concurrently_disconnected_credentials(
    ea, monkeypatch, provider, action
):
    secrets_mod.set_provider_blob(
        provider, {"status": "connected", "enabled": "1", "EA_BEARER_TOKEN": "secret"}
    )
    original = manager.get_provider_blob
    state = {"fired": False}

    def racing_read(p):
        blob = original(p)
        if not state["fired"]:
            state["fired"] = True
            manager.disconnect(p)
        return blob

    original_update = manager.update_provider_blob

    def racing_update(p, mutate):
        if not state["fired"]:
            state["fired"] = True
            manager.disconnect(p)
        return original_update(p, mutate)

    monkeypatch.setattr(manager, "get_provider_blob", racing_read)
    monkeypatch.setattr(manager, "update_provider_blob", racing_update)
    getattr(manager, action)(provider)
    assert state["fired"]
    assert "EA_BEARER_TOKEN" not in secrets_mod.get_provider_blob(provider)


@pytest.mark.parametrize("provider", ["ea", "steam"])
def test_status_updates_after_disconnect_leave_provider_disconnected(ea, provider):
    secrets_mod.set_provider_blob(provider, {"status": "connected", "enabled": "1"})
    manager.disconnect(provider)
    before = secrets_mod.get_provider_blob(provider)
    manager.mark_invalid(provider, error="late")
    manager.mark_verified(provider)
    assert secrets_mod.get_provider_blob(provider) == before


def test_disconnect_during_ea_connect_scan_is_preserved(ea, monkeypatch):
    def extract():
        manager.disconnect("ea")
        return "scanned-token", {}

    monkeypatch.setattr(ea_session, "extract_ea_desktop_token", extract)
    with pytest.raises(ValueError):
        manager.enable_local("ea")
    blob = secrets_mod.get_provider_blob("ea")
    assert blob["disabled"] is True
    assert "EA_BEARER_TOKEN" not in blob


def test_enable_local_preserves_concurrent_metadata(ea, monkeypatch):
    secrets_mod.set_provider_blob("gog_galaxy", {"disabled": True})
    original = manager.get_provider_blob

    def racing_read(p):
        blob = original(p)
        current = secrets_mod.get_provider_blob(p)
        current["concurrent"] = "kept"
        secrets_mod.set_provider_blob(p, current)
        return blob

    original_update = manager.update_provider_blob

    def racing_update(p, mutate):
        current = secrets_mod.get_provider_blob(p)
        current["concurrent"] = "kept"
        secrets_mod.set_provider_blob(p, current)
        return original_update(p, mutate)

    monkeypatch.setattr(manager, "get_provider_blob", racing_read)
    monkeypatch.setattr(manager, "update_provider_blob", racing_update)
    manager.enable_local("gog_galaxy")
    blob = secrets_mod.get_provider_blob("gog_galaxy")
    assert not blob.get("disabled")
    assert blob.get("concurrent") == "kept"
