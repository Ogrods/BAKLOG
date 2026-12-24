"""Tests for fetch_ea CLI status checks, error handling, and exit codes."""

from __future__ import annotations

import base64
import json
import sys
import time

from clients.ea_client import EaAuthError, EaCaptureError
from clients.ea_session import EaDesktopNotRunningError
from fetchers._progress import EXIT_CODE_AUTH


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


def test_ea_connected_respects_disabled_and_opt_in(monkeypatch) -> None:
    import fetchers.fetch_ea as fetch_ea

    monkeypatch.setattr(fetch_ea, "is_local_provider_disabled", lambda _p: False)
    monkeypatch.setattr(fetch_ea, "get_provider_blob", lambda _p: {})
    assert fetch_ea._ea_connected() is False

    monkeypatch.setattr(
        fetch_ea,
        "get_provider_blob",
        lambda _p: {"enabled": True, "EA_BEARER_TOKEN": "tok"},
    )
    assert fetch_ea._ea_connected() is True

    monkeypatch.setattr(fetch_ea, "is_local_provider_disabled", lambda _p: True)
    assert fetch_ea._ea_connected() is False


def test_desktop_not_running_exits_1_without_marking_invalid(monkeypatch) -> None:
    import fetchers.fetch_ea as fetch_ea

    monkeypatch.setattr(fetch_ea, "_ea_connected", lambda: True)
    monkeypatch.setattr(fetch_ea, "resolve_env", lambda *_a, **_k: "")

    def _closed():
        raise EaDesktopNotRunningError("EA Desktop is not running.")

    monkeypatch.setattr(fetch_ea, "extract_ea_desktop_token", _closed)

    invalid_calls: list = []
    monkeypatch.setattr(
        fetch_ea,
        "mark_invalid",
        lambda *a, **k: invalid_calls.append((a, k)),
    )
    monkeypatch.setattr(sys, "argv", ["fetch_ea", "--skip-hltb"])
    code = fetch_ea.main()
    assert code == 1
    assert invalid_calls == []


def test_capture_error_does_not_mark_invalid(monkeypatch) -> None:
    import fetchers.fetch_ea as fetch_ea

    monkeypatch.setattr(fetch_ea, "_ea_connected", lambda: True)
    monkeypatch.setattr(fetch_ea, "resolve_env", lambda *_a, **_k: "")

    def _no_token():
        raise EaCaptureError("no signed-in token in memory")

    monkeypatch.setattr(fetch_ea, "extract_ea_desktop_token", _no_token)

    invalid_calls: list = []
    monkeypatch.setattr(
        fetch_ea,
        "mark_invalid",
        lambda *a, **k: invalid_calls.append((a, k)),
    )
    monkeypatch.setattr(sys, "argv", ["fetch_ea", "--skip-hltb"])
    code = fetch_ea.main()
    assert code == 1
    assert invalid_calls == []


def test_expired_cached_token_marks_invalid_exit_auth(monkeypatch) -> None:
    import fetchers.fetch_ea as fetch_ea

    expired_tok = _make_rs256_token(ttl_sec=-60)
    monkeypatch.setattr(fetch_ea, "_ea_connected", lambda: True)
    monkeypatch.setattr(
        fetch_ea,
        "extract_ea_desktop_token",
        lambda: (_ for _ in ()).throw(EaDesktopNotRunningError("closed")),
    )
    monkeypatch.setattr(fetch_ea, "resolve_env", lambda *_a, **_k: expired_tok)

    invalid_calls: list = []
    monkeypatch.setattr(
        fetch_ea,
        "mark_invalid",
        lambda *a, **k: invalid_calls.append((a, k)),
    )
    monkeypatch.setattr(sys, "argv", ["fetch_ea", "--skip-hltb"])
    code = fetch_ea.main()
    assert code == EXIT_CODE_AUTH
    assert len(invalid_calls) == 1


def test_dump_debug_keeps_diagnostics_when_token_lookup_raises(monkeypatch) -> None:
    import fetchers.fetch_ea as fetch_ea

    expired_tok = _make_rs256_token(ttl_sec=-60)
    monkeypatch.setattr(fetch_ea, "_ea_connected", lambda: True)
    monkeypatch.setattr(
        fetch_ea,
        "extract_ea_desktop_token",
        lambda: (_ for _ in ()).throw(EaDesktopNotRunningError("closed")),
    )
    monkeypatch.setattr(fetch_ea, "resolve_env", lambda *_a, **_k: expired_tok)
    monkeypatch.setattr(fetch_ea, "mark_invalid", lambda *_a, **_k: None)
    written: list[dict] = []
    monkeypatch.setattr(fetch_ea, "_write_fetch_debug", lambda d: written.append(dict(d)))
    monkeypatch.setattr(sys, "argv", ["fetch_ea", "--skip-hltb", "--dump-debug"])

    assert fetch_ea.main() == EXIT_CODE_AUTH
    assert len(written) == 1
    assert written[0]["memory_scan_error"] == "closed"
    assert written[0]["stored_token_expired"] is True
    assert expired_tok not in json.dumps(written[0])


def test_empty_owned_without_allow_empty_exits_2(monkeypatch) -> None:
    import fetchers.fetch_ea as fetch_ea

    tok = _make_rs256_token(ttl_sec=7200)
    monkeypatch.setattr(fetch_ea, "_ea_connected", lambda: True)
    monkeypatch.setattr(fetch_ea, "extract_ea_desktop_token", lambda: (tok, {}))
    monkeypatch.setattr(fetch_ea, "mark_connected_if_enabled", lambda *_a, **_k: True)

    class Client:
        def __init__(self, _token: str) -> None:
            pass

        def get_owned_games(self) -> list[dict]:
            return []

    monkeypatch.setattr(fetch_ea, "EaClient", Client)
    monkeypatch.setattr(sys, "argv", ["fetch_ea", "--skip-hltb"])
    code = fetch_ea.main()
    assert code == 2


def test_graphql_unauthorized_marks_invalid_exit_auth(monkeypatch) -> None:
    import fetchers.fetch_ea as fetch_ea

    tok = _make_rs256_token(ttl_sec=7200)
    monkeypatch.setattr(fetch_ea, "_ea_connected", lambda: True)
    monkeypatch.setattr(fetch_ea, "extract_ea_desktop_token", lambda: (tok, {}))
    monkeypatch.setattr(fetch_ea, "mark_connected_if_enabled", lambda *_a, **_k: True)

    class Client:
        def __init__(self, _token: str) -> None:
            pass

        def get_owned_games(self) -> list[dict]:
            raise EaAuthError("EA GraphQL unauthorized (401)")

    monkeypatch.setattr(fetch_ea, "mark_invalid", lambda *_a, **_k: None)
    monkeypatch.setattr(fetch_ea, "EaClient", Client)
    monkeypatch.setattr(sys, "argv", ["fetch_ea", "--skip-hltb"])
    code = fetch_ea.main()
    assert code == EXIT_CODE_AUTH