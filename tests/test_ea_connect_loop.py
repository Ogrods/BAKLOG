"""Tests for EA fetcher filtering, multi-storefront deduplication, and token fallback."""

from __future__ import annotations

import base64
import json
import time

from clients.ea_client import EaAuthError
from clients.ea_session import EaDesktopNotRunningError
from fetchers import fetch_ea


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


def test_should_include_filters_null_product_and_demos() -> None:
    assert fetch_ea._should_include({"originOfferId": "DR:231255400", "product": None}) is False
    assert (
        fetch_ea._should_include(
            {
                "originOfferId": "OFR-DEMO",
                "product": {"name": "Game Demo", "baseItem": {"gameType": "DEMO"}},
            }
        )
        is False
    )
    assert (
        fetch_ea._should_include(
            {
                "originOfferId": "OFR-REAL",
                "product": {"name": "SimCity 2000", "baseItem": {"gameType": "GAME"}},
            }
        )
        is True
    )


def test_dedupe_items_prefers_ea_storefront_and_adds_linked_tags() -> None:
    steam_row = {
        "originOfferId": "OFR-1",
        "_queried_storefront": "STEAM",
        "product": {"name": "Titanfall 2", "gameSlug": "titanfall-2"},
    }
    ea_row = {
        "originOfferId": "OFR-1",
        "_queried_storefront": "EA",
        "product": {"name": "Titanfall 2", "gameSlug": "titanfall-2"},
    }
    deduped = fetch_ea._dedupe_items([steam_row, ea_row])
    assert len(deduped) == 1
    assert deduped[0]["_queried_storefront"] == "EA"
    assert fetch_ea._tags_for(steam_row) == ["steam_linked"]


def test_resolve_juno_token_falls_back_to_stored_cache_when_app_closed(monkeypatch) -> None:
    cached_tok = _make_rs256_token(ttl_sec=3600)

    def _closed():
        raise EaDesktopNotRunningError("EA Desktop is not running.")

    monkeypatch.setattr("fetchers.fetch_ea.extract_ea_desktop_token", _closed)
    monkeypatch.setattr("fetchers.fetch_ea.resolve_env", lambda *_a, **_k: cached_tok)

    tok, src, _dbg = fetch_ea._resolve_juno_token()
    assert tok == cached_tok
    assert src == "stored_cache"


def test_resolve_juno_token_raises_when_app_closed_and_cache_expired(monkeypatch) -> None:
    expired_tok = _make_rs256_token(ttl_sec=-60)

    def _closed():
        raise EaDesktopNotRunningError("EA Desktop is not running.")

    monkeypatch.setattr("fetchers.fetch_ea.extract_ea_desktop_token", _closed)
    monkeypatch.setattr("fetchers.fetch_ea.resolve_env", lambda *_a, **_k: expired_tok)

    try:
        fetch_ea._resolve_juno_token()
        raised = False
    except EaAuthError as exc:
        raised = "expired" in str(exc).lower()
    assert raised