"""Tests for EA Desktop Juno JWT validation, memory scan selection, and probe."""

from __future__ import annotations

import base64
import json
import time

import pytest

from clients.ea_client import EaAuthError
from clients.ea_session import (
    EA_COOKIE_SESSION,
    EaDesktopNotRunningError,
    decode_juno_jwt,
    extract_ea_desktop_token,
    is_ea_token_fresh,
    is_valid_juno_access_token,
    probe_ea_token,
)


def _make_jwt(header: dict, payload: dict, sig: str = "sig123") -> str:
    def _enc(obj: dict) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    return f"{_enc(header)}.{_enc(payload)}.{sig}"


def test_decode_and_validate_juno_access_token() -> None:
    now = 1_800_000_000.0
    valid_tok = _make_jwt(
        {"alg": "RS256", "typ": "JWT"},
        {
            "azp": "JUNO_PC_CLIENT",
            "exp": int(now + 7200),
            "nexus": {"sco": "openid profile", "cli": "juno", "enc": "abc"},
        },
    )
    decoded = decode_juno_jwt(valid_tok)
    assert decoded is not None
    assert decoded[1]["azp"] == "JUNO_PC_CLIENT"

    ok, exp = is_valid_juno_access_token(valid_tok, now=now)
    assert ok is True
    assert exp == float(int(now + 7200))
    assert is_ea_token_fresh(valid_tok) is True


def test_rejects_refresh_token_without_sco_and_expired_token() -> None:
    now = 1_800_000_000.0
    refresh_like = _make_jwt(
        {"alg": "RS256"},
        {
            "azp": "JUNO_PC_CLIENT",
            "exp": int(now + 86400),
            "nexus": {"uid": "12345", "enc": "xyz"},
        },
    )
    ok_refresh, _ = is_valid_juno_access_token(refresh_like, now=now)
    assert ok_refresh is False

    expired_tok = _make_jwt(
        {"alg": "RS256"},
        {
            "azp": "JUNO_PC_CLIENT",
            "exp": int(now - 10),
            "nexus": {"sco": "openid", "enc": "xyz"},
        },
    )
    ok_exp, _ = is_valid_juno_access_token(expired_tok, now=now)
    assert ok_exp is False
    assert is_ea_token_fresh(EA_COOKIE_SESSION) is False


def test_extract_ea_desktop_token_picks_latest_exp(monkeypatch) -> None:
    now = time.time()
    older = _make_jwt(
        {"alg": "RS256"},
        {"azp": "JUNO_PC_CLIENT", "exp": int(now + 3600), "nexus": {"sco": "basic"}},
    )
    newer = _make_jwt(
        {"alg": "RS256"},
        {"azp": "JUNO_PC_CLIENT", "exp": int(now + 86400), "nexus": {"sco": "basic"}},
    )

    monkeypatch.setattr("clients.ea_session.sys.platform", "win32")
    monkeypatch.setattr(
        "clients.ea_session._find_ea_pids_win32",
        lambda: [(1001, "eadesktop.exe"), (1002, "eabackgroundservice.exe")],
    )

    def fake_scan(pid: int, *, now: float):
        if pid == 1001:
            return [(float(int(time.time() + 3600)), older), (float(int(time.time() + 86400)), newer)], True
        return [], False

    monkeypatch.setattr("clients.ea_session._scan_pid_for_juno_tokens", fake_scan)
    tok, diag = extract_ea_desktop_token()
    assert tok == newer
    assert diag["opened_any"] is True
    assert diag["selected_pid"] == 1001


def test_extract_ea_desktop_token_non_admin_inaccessible_pids_raises_not_running(monkeypatch) -> None:
    monkeypatch.setattr("clients.ea_session.sys.platform", "win32")
    monkeypatch.setattr(
        "clients.ea_session._find_ea_pids_win32",
        lambda: [(2002, "eabackgroundservice.exe")],
    )
    monkeypatch.setattr(
        "clients.ea_session._scan_pid_for_juno_tokens",
        lambda _pid, *, now: ([], False),
    )

    with pytest.raises(EaDesktopNotRunningError):
        extract_ea_desktop_token()


def test_probe_ea_token_checks_freshness_and_probes_client(monkeypatch) -> None:
    bad = probe_ea_token("not-a-jwt")
    assert bad["ok"] is False

    now = time.time()
    good_jwt = _make_jwt(
        {"alg": "RS256"},
        {"azp": "JUNO_PC_CLIENT", "exp": int(now + 3600), "nexus": {"sco": "basic"}},
    )

    class OkClient:
        def __init__(self, _tok: str) -> None:
            pass

        def probe_owned_games(self) -> None:
            return None

    monkeypatch.setattr("clients.ea_session.EaClient", OkClient)
    assert probe_ea_token(good_jwt)["ok"] is True

    class FailClient:
        def __init__(self, _tok: str) -> None:
            pass

        def probe_owned_games(self) -> None:
            raise EaAuthError("401 unauthorized")

    monkeypatch.setattr("clients.ea_session.EaClient", FailClient)
    fail_out = probe_ea_token(good_jwt)
    assert fail_out["ok"] is False
    assert "401" in (fail_out.get("error") or "")