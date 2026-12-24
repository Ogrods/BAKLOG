"""secrets.bin stays consistent when the server and fetcher subprocesses both write it."""

from __future__ import annotations

import pytest

import auth.manager as manager
from auth import secrets as secrets_mod

PROFILE = "test-profile"


@pytest.fixture()
def isolated_auth(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(secrets_mod, "AUTH_DIR", tmp_path)
    monkeypatch.setattr(secrets_mod, "SECRETS_FILE", tmp_path / "secrets.bin")
    monkeypatch.setattr(secrets_mod, "MASTER_KEY_FILE", tmp_path / ".master_key")
    monkeypatch.setattr(secrets_mod, "PROFILE_ID_OVERRIDE", PROFILE)
    monkeypatch.setattr(secrets_mod, "_load_keyring_key", lambda: None)
    monkeypatch.setattr(secrets_mod, "_save_keyring_key", lambda key: False)
    monkeypatch.setattr(manager, "_clear_probe_strike", lambda *_a: None)
    monkeypatch.setattr(manager, "clear_browser_session", lambda _p: None)
    secrets_mod.reset_cache()
    secrets_mod.set_master_password_override(None)
    yield tmp_path
    secrets_mod.reset_cache()


def _write_from_other_process(provider: str, blob: dict) -> None:
    """Rewrite secrets.bin the way another process would, bypassing this process's cache."""
    doc = secrets_mod.load_doc()
    doc["providers"][provider] = blob
    secrets_mod._atomic_write_secrets(secrets_mod._encrypt_doc(doc, PROFILE))


def test_cache_sees_write_from_another_process(isolated_auth) -> None:
    secrets_mod.set_provider_blob("steam", {"token": "old"})
    assert secrets_mod.get_provider_blob("steam") == {"token": "old"}

    _write_from_other_process("steam", {"token": "new"})

    assert secrets_mod.get_provider_blob("steam") == {"token": "new"}


def test_update_provider_blob_applies_or_skips(isolated_auth) -> None:
    secrets_mod.set_provider_blob("ea", {"n": 1})

    saved = secrets_mod.update_provider_blob("ea", lambda b: {**b, "n": b["n"] + 1})
    assert saved == {"n": 2}

    assert secrets_mod.update_provider_blob("ea", lambda _b: None) is None
    assert secrets_mod.get_provider_blob("ea") == {"n": 2}


def test_interprocess_lock_excludes_another_handle(isolated_auth) -> None:
    lock_path = isolated_auth / "secrets.bin.lock"
    with secrets_mod._interprocess_lock():
        with open(lock_path, "a+b") as other:
            with pytest.raises(TimeoutError):
                secrets_mod._acquire_file_lock(other, timeout=0.2)
        # Re-entrant in the holding process.
        secrets_mod.set_provider_blob("steam", {"token": "x"})
    with open(lock_path, "a+b") as other:
        secrets_mod._acquire_file_lock(other, timeout=0.2)
        secrets_mod._release_file_lock(other)


def test_running_fetch_cannot_restore_ea_token_after_disconnect(isolated_auth) -> None:
    assert manager.mark_connected_if_enabled("ea", {"EA_BEARER_TOKEN": "old", "enabled": "1"})
    assert secrets_mod.get_provider_blob("ea")["EA_BEARER_TOKEN"] == "old"

    # The server process handles Disconnect while this (fetcher) process holds a cached copy.
    _write_from_other_process("ea", {"disabled": True})

    assert not manager.mark_connected_if_enabled(
        "ea", {"EA_BEARER_TOKEN": "new", "enabled": "1"}, extra={"EA_JUNO_SUB": "acct"}
    )
    blob = secrets_mod.get_provider_blob("ea")
    assert blob == {"disabled": True}
    assert manager.is_local_provider_disabled("ea")


def test_disconnect_clears_ea_credential_atomically(isolated_auth) -> None:
    manager.mark_connected_if_enabled(
        "ea", {"EA_BEARER_TOKEN": "tok", "enabled": "1"}, extra={"EA_JUNO_SUB": "acct"}
    )

    manager.disconnect("ea")

    blob = secrets_mod.get_provider_blob("ea")
    assert blob["disabled"] is True
    for key in ("EA_BEARER_TOKEN", "EA_JUNO_SUB", "enabled", "status"):
        assert key not in blob
