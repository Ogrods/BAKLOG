"""Credentials encrypted before the cryptography upgrade remain readable."""

from __future__ import annotations

import json
from base64 import b64decode
from pathlib import Path

import pytest

from auth import secrets

FIXTURE = Path(__file__).parent / "fixtures" / "auth_secrets_cryptography50.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
EXPECTED = {
    "providers": {"steam": {"status": "connected", "STEAM_API_KEY": "synthetic-test-key"}},
    "settings": {"master_password_enabled": False},
}


@pytest.mark.parametrize("case", ["keyring", "legacy", "password", "password_legacy"])
def test_cryptography50_credentials_decrypt_and_resave(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = tmp_path / "auth"
    auth.mkdir()
    monkeypatch.setattr(secrets, "AUTH_DIR", auth)
    monkeypatch.setattr(secrets, "SECRETS_FILE", auth / "secrets.bin")
    monkeypatch.setattr(secrets, "MASTER_KEY_FILE", auth / ".master_key")
    monkeypatch.setattr(secrets, "PROFILE_ID_OVERRIDE", DATA["profile"])
    monkeypatch.setattr(secrets, "_cache", None)
    monkeypatch.setattr(secrets, "_cache_key", None)
    monkeypatch.setattr(secrets, "_mpw_kdf_stale", False)

    stored = DATA["cases"][case]
    (auth / "secrets.bin").write_bytes(b64decode(stored["secrets"]))
    if "salt" in stored:
        (auth / ".mpw.salt").write_bytes(b64decode(stored["salt"]))
        monkeypatch.setattr(secrets, "_master_password", "synthetic compatibility passphrase")
    else:
        monkeypatch.setattr(secrets, "_master_password", None)
        master = b64decode(DATA["master"])
        monkeypatch.setattr(secrets, "_load_keyring_key", lambda: master)

    assert DATA["cryptography"] == "50.0.2"
    assert secrets.load_doc() == EXPECTED
    assert secrets.get_provider_blob("steam") == EXPECTED["providers"]["steam"]

    secrets.set_provider_blob("epic", {"status": "connected", "token": "synthetic-new-key"})
    secrets.reset_cache()
    reloaded = secrets.load_doc()
    assert reloaded["providers"]["steam"] == EXPECTED["providers"]["steam"]
    assert reloaded["providers"]["epic"] == {"status": "connected", "token": "synthetic-new-key"}
