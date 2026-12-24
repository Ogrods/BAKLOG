"""Tests for EA Desktop token handoff and catalog output in fetch_ea."""

from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path

import pytest

from shared import profile_paths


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


@pytest.fixture
def isolated_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    prof_dir = tmp_path / "profiles" / "handoff"
    prof_dir.mkdir(parents=True)
    (prof_dir / "cache" / "ea").mkdir(parents=True)
    (tmp_path / "profiles" / "index.json").write_text(
        json.dumps(
            {
                "active": "handoff",
                "profiles": [{"id": "handoff", "label": "H", "created_at": "t"}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(profile_paths, "ROOT", tmp_path)
    monkeypatch.setattr(profile_paths, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr(profile_paths, "INDEX_FILE", tmp_path / "profiles" / "index.json")
    monkeypatch.setenv("BAKLOG_PROFILE", "handoff")
    return prof_dir


def _owned_game() -> dict:
    return {
        "originOfferId": "Origin.OFR.50.0004152",
        "_queried_storefront": "STEAM",
        "product": {
            "name": "Battlefield 2042",
            "gameSlug": "battlefield-2042",
            "baseItem": {"gameType": "GAME", "isLauncher": False},
            "gameProductUser": {"ownershipMethods": ["STEAM"]},
        },
    }


def test_resolve_juno_token_prefers_live_memory_and_persists(monkeypatch) -> None:
    import fetchers.fetch_ea as fetch_ea

    live_tok = _make_rs256_token(ttl_sec=7200)
    saved: list[tuple[str, dict, dict | None]] = []

    monkeypatch.setattr(
        fetch_ea,
        "extract_ea_desktop_token",
        lambda: (live_tok, {"selected_pid": 999}),
    )
    monkeypatch.setattr(fetch_ea, "get_provider_blob", lambda _p: {})

    def _fake_mark(prov, creds, *, extra=None):
        saved.append((prov, creds, extra))
        return True

    monkeypatch.setattr(fetch_ea, "mark_connected_if_enabled", _fake_mark)

    tok, src, dbg = fetch_ea._resolve_juno_token()
    assert tok == live_tok
    assert src == "ea_desktop_memory"
    assert dbg.get("memory_scan", {}).get("selected_pid") == 999
    assert saved == [("ea", {"EA_BEARER_TOKEN": live_tok, "enabled": "1"}, None)]


def test_main_success_from_live_memory_token(isolated_profile, monkeypatch) -> None:
    import fetchers.fetch_ea as fetch_ea

    tok = _make_rs256_token(ttl_sec=7200)
    out = isolated_profile / "games_ea.json"

    monkeypatch.setattr(fetch_ea, "_ea_connected", lambda: True)
    monkeypatch.setattr(
        fetch_ea,
        "extract_ea_desktop_token",
        lambda: (tok, {"selected_pid": 999}),
    )
    monkeypatch.setattr(fetch_ea, "mark_connected_if_enabled", lambda *_a, **_k: True)
    monkeypatch.setattr(fetch_ea, "catalog_file", lambda _p: out)
    client_tokens: list[str] = []

    class Client:
        def __init__(self, token: str) -> None:
            client_tokens.append(token)

        def get_owned_games(self) -> list[dict]:
            return [_owned_game()]

        def get_play_times(self, _slugs: list[str]) -> list[dict]:
            return []

    monkeypatch.setattr(fetch_ea, "EaClient", Client)
    monkeypatch.setattr(sys, "argv", ["fetch_ea", "--skip-hltb"])

    code = fetch_ea.main()
    assert code == 0
    assert client_tokens == [tok]
    assert out.is_file()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["game_count"] == 1
    assert data["games"][0]["name"] == "Battlefield 2042"