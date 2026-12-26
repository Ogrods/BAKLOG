# ruff: noqa: F811
"""Steam app details expire gradually and refreshed metadata reaches catalog rows."""

from __future__ import annotations

import importlib
import json
import os
import sys
import time
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from clients.steam_client import SteamClient
from tests.test_prerelease_0937_steam import env  # noqa: F401

_ORIGINAL_GET_APP_DETAILS = SteamClient.get_app_details

FRESH = {
    "type": "game",
    "name": "Game",
    "genres": [{"description": "Action"}],
    "categories": [],
    "release_date": {"date": "1 Dec, 2026", "coming_soon": False},
    "metacritic": {"score": 90},
    "developers": ["Dev"],
}


def _age(path, days=60):
    t = time.time() - days * 86400
    os.utime(path, (t, t))


def _response(appid, data):
    r = MagicMock()
    r.json.return_value = {str(appid): {"success": True, "data": data}}
    return r


def test_expired_app_details_refresh_with_a_per_run_limit(tmp_path, monkeypatch):
    client = SteamClient("k", "s", cache_dir=tmp_path)
    old = {"type": "game", "name": "Old", "genres": [{"description": "Early Access"}]}
    for appid in range(1, 101):
        client._write_cache("appdetails", str(appid), {"success": True, "data": old})
        _age(client._cache_path("appdetails", str(appid)))
    calls = []

    def fake_get(url, params):
        appid = int(params["appids"])
        calls.append(appid)
        return _response(appid, FRESH)

    monkeypatch.setitem(SteamClient.get_app_details.__globals__, "_get_with_retry", fake_get)
    monkeypatch.setattr(SteamClient, "_throttle_store", lambda *a, **k: None)

    results = [client.get_app_details(appid) for appid in range(1, 101)]
    assert 0 < len(calls) <= 50
    assert results[0]["data"] == FRESH
    assert results[-1]["data"] == old
    # A fresh cache entry is reused.
    client.get_app_details(1)
    assert calls.count(1) == 1


def test_failed_expired_refresh_keeps_cached_details(tmp_path, monkeypatch):
    import requests

    client = SteamClient("k", "s", cache_dir=tmp_path)
    client._write_cache("appdetails", "1", {"success": True, "data": FRESH})
    _age(client._cache_path("appdetails", "1"))
    fake = MagicMock(side_effect=requests.ConnectionError("offline"))
    monkeypatch.setitem(SteamClient.get_app_details.__globals__, "_get_with_retry", fake)
    monkeypatch.setattr(SteamClient, "_throttle_store", lambda *a, **k: None)
    assert client.get_app_details(1)["data"] == FRESH
    assert fake.call_count == 1


def _real_client(env, monkeypatch):
    from clients import steam_client

    monkeypatch.setattr(SteamClient, "get_app_details", _ORIGINAL_GET_APP_DETAILS)
    client = SteamClient("k", "s", cache_dir=env.root / "cache" / "steam")
    calls = []

    def fake_get(url, params):
        appid = int(params["appids"])
        calls.append(appid)
        return _response(appid, FRESH)

    monkeypatch.setitem(SteamClient.get_app_details.__globals__, "_get_with_retry", fake_get)
    monkeypatch.setattr(SteamClient, "_throttle_store", lambda *a, **k: None)
    monkeypatch.setattr(
        SteamClient,
        "get_review_summary",
        lambda self, appid, **kw: {
            "percent_positive": 80,
            "total_reviews": 100,
            "review_score_desc": "Positive",
            "fetched_at": datetime.now(UTC).isoformat(),
        },
    )
    return steam_client, client, calls


def _old_row(appid=1):
    return {
        "appid": appid,
        "id": appid,
        "store": "steam",
        "name": "Game",
        "type": "game",
        "genres": ["Early Access"],
        "release_date": "Coming soon",
        "early_access": True,
        "coop_online": True,
        "metacritic_score": 70,
        "steam_review_percent": 80,
        "steam_reviews_fetched_at": datetime.now(UTC).isoformat(),
    }


@pytest.mark.parametrize("only_new", [True, False])
def test_steam_library_refreshes_expired_metadata(env, monkeypatch, only_new):
    _, client, calls = _real_client(env, monkeypatch)
    fg = importlib.import_module("fetchers.fetch_games")
    env.write("games_steam.json", {"games": [_old_row()]})
    client._write_cache(
        "appdetails",
        "1",
        {"success": True, "data": {"type": "game", "genres": [{"description": "Early Access"}]}},
    )
    _age(client._cache_path("appdetails", "1"))
    monkeypatch.setattr(client, "get_owned_games", lambda: [{"appid": 1, "name": "Game"}])
    monkeypatch.setattr(fg, "resolve_env", lambda *a, **k: "x")
    monkeypatch.setattr(fg, "SteamClient", lambda *a, **k: client)
    monkeypatch.setattr(fg, "HltbClient", MagicMock())
    args = ["fetch_games.py", "--skip-hltb"] + (["--only-new"] if only_new else [])
    monkeypatch.setattr(sys, "argv", args)
    with patch("dotenv.load_dotenv"):
        assert fg.main() == 0
    row = env.row("games_steam.json")
    assert calls == [1]
    assert row["early_access"] is False
    assert row["genres"] == ["Action"]
    assert row["release_date"] == "1 Dec, 2026"
    assert row["metacritic_score"] == 90


def test_tags_update_steam_filled_fields_for_same_match(env, monkeypatch):
    env.details[10] = FRESH
    env.write(
        "games_gog.json",
        {
            "games": [
                {
                    "id": "1",
                    "name": "Game",
                    "store": "gog",
                    "steam_appid": 10,
                    "steam_tags_appid": 10,
                    "steam_filled_fields": ["early_access", "metacritic_score", "release_date"],
                    "early_access": True,
                    "metacritic_score": 70,
                    "release_date": "Coming soon",
                    "genres": ["Store genre"],
                }
            ]
        },
    )
    env.write("cache/steam_review_map.json", {"gog:1": 10})
    assert env.run_tags() == 0
    row = env.row()
    assert row["early_access"] is False
    assert row["metacritic_score"] == 90
    assert row["release_date"] == "1 Dec, 2026"
    assert row["genres"] == ["Store genre"]


@pytest.mark.parametrize("returned", ["full", "price_only"])
def test_wishlist_applies_new_metadata_immediately(env, monkeypatch, returned):
    fw = importlib.import_module("fetchers.fetch_wishlist")
    row = {**_old_row(), "store": "wishlist", "release_coming_soon": True}
    env.write("games_wishlist.json", {"games": [row]})
    steam = MagicMock()
    steam.cached_app_details.side_effect = [None, FRESH] if returned == "price_only" else [None, FRESH]
    steam.refresh_catalog_app_details.return_value = FRESH if returned == "full" else {"price_overview": {}}
    monkeypatch.setattr(
        fw,
        "fetch_steam_prices",
        lambda *_: {
            1: {"price_overview": {"currency": "USD", "final": 999, "initial": 1999, "discount_percent": 50}}
        },
    )
    monkeypatch.setattr(fw, "resolve_env", lambda *a, **k: "x")
    monkeypatch.setattr(fw, "fetch_wishlist_items", lambda *_a: [{"appid": 1}])
    monkeypatch.setattr(fw, "SteamClient", lambda *a, **k: steam)
    monkeypatch.setattr(fw, "HltbClient", MagicMock())
    monkeypatch.setattr(fw, "apply_fx_before_wishlist_write", lambda p: p)
    monkeypatch.setattr(sys, "argv", ["fetch_wishlist.py", "--skip-hltb", "--only-new"])
    assert fw.main() == 0
    out = json.loads((env.root / "games_wishlist.json").read_text(encoding="utf-8"))["games"][0]
    assert out["early_access"] is False
    assert out["release_coming_soon"] is False
    assert out["release_date"] == "1 Dec, 2026"
    assert out["metacritic_score"] == 90

@pytest.mark.parametrize("coming_soon", [True, False])
def test_incremental_wishlist_combines_batched_prices_and_metadata(env, monkeypatch, coming_soon):
    _, client, calls = _real_client(env, monkeypatch)
    fw = importlib.import_module("fetchers.fetch_wishlist")
    row = {**_old_row(), "store": "wishlist", "release_coming_soon": coming_soon}
    env.write("games_wishlist.json", {"games": [row]})
    age = 2 if coming_soon else 60
    client._write_cache(
        "appdetails",
        "1",
        {
            "success": True,
            "fetched_at": datetime.fromtimestamp(time.time() - age * 86400, UTC).isoformat(),
            "data": {"type": "game", "release_date": {"date": "Coming soon", "coming_soon": coming_soon}},
        },
    )
    price_calls = []

    def prices(_steam, ids):
        price_calls.append(list(ids))
        return {1: {"price_overview": {"currency": "USD", "final": 999, "initial": 1999, "discount_percent": 50}}}

    monkeypatch.setattr(fw, "fetch_steam_prices", prices)
    monkeypatch.setattr(fw, "resolve_env", lambda *a, **k: "x")
    monkeypatch.setattr(fw, "fetch_wishlist_items", lambda *_a: [{"appid": 1}])
    monkeypatch.setattr(fw, "SteamClient", lambda *a, **k: client)
    monkeypatch.setattr(fw, "HltbClient", MagicMock())
    monkeypatch.setattr(fw, "apply_fx_before_wishlist_write", lambda p: p)
    monkeypatch.setattr(sys, "argv", ["fetch_wishlist.py", "--skip-hltb", "--only-new"])
    for _ in range(2):
        assert fw.main() == 0
    out = json.loads((env.root / "games_wishlist.json").read_text(encoding="utf-8"))["games"][0]
    assert calls == [1]
    assert price_calls == [[1], [1]]
    assert out["release_coming_soon"] is False
    assert out["release_date"] == "1 Dec, 2026"
    assert out["price"] == "$9.99"
