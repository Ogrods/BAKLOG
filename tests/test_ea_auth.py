"""Tests for EA local-provider status, opt-in, and token resolution."""

from __future__ import annotations

import base64
import json
import time

import pytest

import clients.ea_session as ea_session_mod
from auth.manager import _provider_state, disconnect, enable_local
from auth.registry import PROVIDERS
from clients.ea_session import EaDesktopNotRunningError


def _make_rs256_token(ttl_sec: int = 7200) -> str:
    def _enc(obj: dict) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    hdr = {"alg": "RS256"}
    pay = {
        "azp": "JUNO_PC_CLIENT",
        "exp": int(time.time() + ttl_sec),
        "nexus": {"sco": "openid profile", "enc": "abc"},
    }
    return f"{_enc(hdr)}.{_enc(pay)}.sig"


def test_ea_provider_registered_as_win32_local() -> None:
    spec = PROVIDERS["ea"]
    assert spec.kind == "local"
    assert spec.platforms == ("win32",)
    assert spec.env_keys == ("EA_BEARER_TOKEN",)


def test_enable_local_ea_stores_token_and_disconnect_clears(monkeypatch) -> None:
    blob_store: dict[str, dict] = {}
    token = _make_rs256_token()

    monkeypatch.setattr("auth.manager.get_provider_blob", lambda _p: dict(blob_store.get("ea", {})))
    monkeypatch.setattr(
        "auth.manager.set_provider_blob",
        lambda _p, b: blob_store.__setitem__("ea", dict(b)),
    )

    def _fake_update(_p, mutate):
        out = mutate(dict(blob_store.get("ea", {})))
        if out is not None:
            blob_store["ea"] = dict(out)
        return out

    monkeypatch.setattr("auth.manager.update_provider_blob", _fake_update)
    monkeypatch.setattr("auth.manager.clear_browser_session", lambda _p: None)
    monkeypatch.setattr("auth.manager.spec_for", lambda _p: PROVIDERS["ea"])
    monkeypatch.setattr(
        ea_session_mod,
        "extract_ea_desktop_token",
        lambda: (token, {"selected_pid": 4242}),
    )

    enable_local("ea")
    assert blob_store["ea"]["EA_BEARER_TOKEN"] == token
    assert blob_store["ea"]["status"] == "connected"
    assert blob_store["ea"]["enabled"] in (True, "1")

    disconnect("ea")
    assert blob_store["ea"]["disabled"] is True
    assert "EA_BEARER_TOKEN" not in blob_store["ea"]
    assert "enabled" not in blob_store["ea"]


def test_enable_local_ea_surfaces_desktop_not_running_error(monkeypatch) -> None:
    monkeypatch.setattr("auth.manager.spec_for", lambda _p: PROVIDERS["ea"])

    def _fail():
        raise EaDesktopNotRunningError("EA Desktop is not running.")

    monkeypatch.setattr(ea_session_mod, "extract_ea_desktop_token", _fail)
    with pytest.raises(ValueError, match="EA Desktop is not running"):
        enable_local("ea")


def test_provider_state_respects_opt_in_and_expired_token(monkeypatch) -> None:
    expired = _make_rs256_token(ttl_sec=-120)
    blobs: dict[str, dict] = {
        "ea": {"enabled": True, "status": "expired", "EA_BEARER_TOKEN": expired}
    }

    monkeypatch.setattr("auth.manager.spec_for", lambda _p: PROVIDERS["ea"])
    monkeypatch.setattr("auth.manager.get_provider_blob", lambda _p: dict(blobs.get("ea", {})))
    monkeypatch.setattr("auth.manager.platform_supported", lambda _plats: True)
    monkeypatch.setattr(ea_session_mod, "ea_desktop_running", lambda: False)

    assert _provider_state("ea") == "expired"

    blobs["ea"] = {}
    assert _provider_state("ea") == "disconnected"