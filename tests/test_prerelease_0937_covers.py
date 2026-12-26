# ruff: noqa: F811
"""ProtonDB and cover data follow changes to the Steam match."""

from __future__ import annotations

import importlib
import sys

import pytest

from tests.test_prerelease_0937_steam import env  # noqa: F401


def _covers(env, monkeypatch, searches=None):
    mod = importlib.import_module("enrichers.enrich_cross_store_images")
    monkeypatch.setattr(mod, "image_url_ok", lambda url: True)
    monkeypatch.setattr(
        mod,
        "steam_search_appid",
        lambda name: (searches.append(name) if searches is not None else None),
    )
    monkeypatch.setattr(sys, "argv", ["covers"])
    return mod.main()


def _proton(monkeypatch, tiers):
    mod = importlib.import_module("enrichers.enrich_protondb")
    monkeypatch.setattr(
        mod,
        "fetch_summary",
        lambda appid: {"tier": tiers[appid], "total": 10} if appid in tiers else False,
    )
    return mod.main([])


def test_gog_wishlist_cover_uses_canonical_map_key(env, monkeypatch):
    env.write(
        "games_wishlist_gog.json",
        {"games": [{"id": 123, "name": "Wish", "store": "wishlist", "wishlist_store": "gog"}]},
    )
    env.write("cache/steam_review_map.json", {"wishlist:gog-123": 20})
    searches = []
    assert _covers(env, monkeypatch, searches) == 0
    row = env.row("games_wishlist_gog.json")
    assert row.get("steam_appid") == 20
    assert searches == []


def test_gog_wishlist_negative_cover_cache_migrates(env, monkeypatch):
    env.write(
        "games_wishlist_gog.json",
        {"games": [{"id": 123, "name": "Wish", "store": "wishlist", "wishlist_store": "gog"}]},
    )
    env.write(
        "cache/cross_store_images_meta.json",
        {
            "no_steam_match": ["wishlist:123"],
            "lowres_checked": ["wishlist:123"],
            "steam_validated": ["wishlist:123"],
        },
    )
    searches = []
    assert _covers(env, monkeypatch, searches) == 0
    meta = env.read("cache/cross_store_images_meta.json")
    assert meta["no_steam_match"] == ["wishlist:gog-123"]
    assert meta["lowres_checked"] == ["wishlist:gog-123"]
    assert meta["steam_validated"] == ["wishlist:gog-123"]
    assert searches == []


def test_changed_match_invalidates_cover_negative_cache(env, monkeypatch):
    env.write("games_gog.json", {"games": [{"id": "1", "name": "Game", "store": "gog", "steam_appid": 10}]})
    env.write("cache/steam_review_map.json", {"gog:1": 10})
    env.write("cache/cross_store_images_meta.json", {"no_steam_match": ["gog:1"]})
    env.overrides(20)
    assert env.run_reviews() == 0
    assert _covers(env, monkeypatch) == 0
    row = env.row()
    assert "/20/" in (row.get("header_image") or "")


def test_cover_enricher_replaces_art_from_another_match(env, monkeypatch):
    env.write(
        "games_gog.json",
        {
            "games": [
                {
                    "id": "1",
                    "name": "Game",
                    "store": "gog",
                    "steam_appid": 20,
                    "header_image": "https://cdn.akamai.steamstatic.com/steam/apps/10/header.jpg",
                    "library_image": "https://cdn.akamai.steamstatic.com/steam/apps/10/library_600x900_2x.jpg",
                    "image_source": "steam_search",
                }
            ]
        },
    )
    env.write("cache/steam_review_map.json", {"gog:1": 20})
    env.write("cache/cross_store_images_meta.json", {"steam_validated": ["gog:1"]})
    assert _covers(env, monkeypatch) == 0
    assert "/20/" in env.row()["header_image"]


@pytest.mark.parametrize("new_tiers", [{20: "silver"}, {}])
def test_protondb_follows_changed_match(env, monkeypatch, new_tiers):
    env.write("games_gog.json", {"games": [{"id": "1", "name": "Game", "store": "gog", "steam_appid": 10}]})
    env.write("cache/steam_review_map.json", {"gog:1": 10})
    assert _proton(monkeypatch, {10: "gold"}) == 0
    assert env.row()["protondb_tier"] == "gold"

    env.write("cache/steam_review_map.json", {"gog:1": 20})
    row = env.row()
    row["steam_appid"] = 20
    env.write("games_gog.json", {"games": [row]})
    assert _proton(monkeypatch, new_tiers) == 0
    assert env.row().get("protondb_tier") == new_tiers.get(20)


def test_review_override_clears_protondb(env, monkeypatch):
    env.write(
        "games_gog.json",
        {
            "games": [
                {
                    "id": "1",
                    "name": "Game",
                    "store": "gog",
                    "steam_appid": 10,
                    "protondb_tier": "gold",
                    "protondb_score": 0.8,
                }
            ]
        },
    )
    env.write("cache/steam_review_map.json", {"gog:1": 10})
    env.overrides("none")
    assert env.run_reviews() == 0
    row = env.row()
    assert row.get("protondb_tier") is None
    assert row.get("protondb_score") is None
