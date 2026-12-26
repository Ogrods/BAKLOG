"""Pre-release regressions for Steam match provenance and review enrichment."""

from __future__ import annotations

import importlib
import json
import sys
from datetime import UTC, datetime

import pytest

from clients.nintendo_catalog import project_nintendo_catalog
from fetchers._base import carry_enrichment, carry_enrichment_from_catalog, merge_cached_row

OLD = {
    "type": "game",
    "name": "Old",
    "categories": [{"description": "Online Co-op"}],
    "genres": [{"description": "Action"}],
    "release_date": {"date": "Mar 15, 2020"},
    "metacritic": {"score": 88},
    "developers": ["Old Dev"],
    "publishers": ["Old Pub"],
    "controller_support": "full",
}
NEW = {
    "type": "game",
    "name": "New",
    "categories": [],
    "genres": [{"description": "Puzzle"}],
    "developers": ["New Dev"],
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    from shared.profile_paths import DEFAULT_PROFILE_ID

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("shared.profile_paths.profile_root", lambda profile_id=None: tmp_path)
    monkeypatch.setattr("shared.profile_paths.get_active_profile_id", lambda: DEFAULT_PROFILE_ID)
    monkeypatch.setattr("auth.manager.get_active_profile_id", lambda: DEFAULT_PROFILE_ID)
    monkeypatch.setenv("STEAM_API_KEY", "test_key")
    monkeypatch.setenv("STEAM_ID", "test_id")
    (tmp_path / "cache").mkdir()
    (tmp_path / "data").mkdir()

    class Env:
        root = tmp_path
        details = {10: OLD, 20: NEW}
        reviews: dict = {10: 80.0, 20: 70.0}

        def write(self, rel, doc):
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(doc), encoding="utf-8")
            return p

        def read(self, rel):
            return json.loads((self.root / rel).read_text(encoding="utf-8"))

        def row(self, name="games_gog.json"):
            return self.read(name)["games"][0]

        def overrides(self, value="__missing__"):
            personal = {} if value == "__missing__" else {"gog:1": {"steam_match_override": value}}
            self.write("data/personal.json", {"personal": personal})

        def run_reviews(self, *args):
            mod = importlib.import_module("enrichers.enrich_steam_reviews")
            monkeypatch.setattr(sys, "argv", ["reviews", "--stores", "gog", "--refresh-stale", "0", *args])
            return mod.main()

        def run_tags(self, *args):
            mod = importlib.import_module("enrichers.enrich_steam_tags")
            return mod.main(["--stores", "gog", *args])

    e = Env()
    e.reviews = {10: 80.0, 20: 70.0}
    e.details = {10: OLD, 20: NEW}

    import requests

    from clients.steam_client import SteamClient

    unexpected_requests: list[str] = []

    def block_network(self, request, **kwargs):
        unexpected_requests.append(request.url)
        raise requests.ConnectionError(f"Unexpected network request in offline test: {request.url}")

    monkeypatch.setattr(requests.sessions.Session, "send", block_network)

    def get_details(self, appid, refresh=False):
        d = e.details.get(int(appid))
        return {"success": bool(d), "data": d}

    def get_reviews(self, appid, refresh=False, **kw):
        pct = e.reviews.get(int(appid))
        return {
            "percent_positive": pct,
            "total_reviews": 100 if pct is not None else 0,
            "review_score_desc": "Positive" if pct is not None else "",
            "fetched_at": datetime.now(UTC).isoformat(),
        }

    reviews = importlib.import_module("enrichers.enrich_steam_reviews")
    tags = importlib.import_module("enrichers.enrich_steam_tags")
    # Other tests remove clients.steam_client from sys.modules and reimport it.
    # Already-loaded enrichers keep the class they originally imported.
    classes = {SteamClient, reviews.SteamClient, tags.SteamClient}
    for client_class in classes:
        monkeypatch.setattr(client_class, "get_details", get_details, raising=False)
        monkeypatch.setattr(client_class, "get_app_details", get_details)
        monkeypatch.setattr(client_class, "get_review_summary", get_reviews)
    monkeypatch.setattr(reviews, "search_appid", lambda name: (10, 1))
    yield e
    assert not unexpected_requests, f"Offline test attempted network requests: {unexpected_requests}"


def _cached():
    return {
        "id": "1",
        "name": "Game",
        "store": "gog",
        "steam_appid": 10,
        "steam_tags_appid": 10,
        "genres": ["Action"],
        "developers": ["Old Dev"],
        "steam_filled_fields": ["developers", "genres"],
    }


def test_incremental_reuse_preserves_steam_provenance(env):
    cached = _cached()
    env.write("games_gog.json", {"games": [cached]})
    from pathlib import Path

    out = carry_enrichment_from_catalog([dict(cached)], Path("games_gog.json"))[0]
    assert out.get("steam_filled_fields") == ["developers", "genres"]


def test_store_supplied_values_remove_steam_provenance():
    cached = _cached()
    out = merge_cached_row(
        {"id": "1", "genres": ["Strategy"], "developers": []},
        cached,
        authoritative=frozenset({"genres", "developers"}),
    )
    assert out["genres"] == ["Strategy"]
    assert out.get("steam_filled_fields") == ["developers"]


def test_nintendo_values_remove_steam_provenance_and_update_art():
    row = {
        **_cached(),
        "store": "nintendo",
        "nintendo_nsuid": "70010000084613",
        "nintendo_genres": ["RPG"],
        "nintendo_box_art": "https://assets.nintendo.com/box.jpg",
        "header_image": "https://cdn.akamai.steamstatic.com/steam/apps/10/header.jpg",
        "library_image": "https://cdn.akamai.steamstatic.com/steam/apps/10/library_600x900_2x.jpg",
        "image_source": "steam_search",
    }
    out = project_nintendo_catalog(row)
    assert out["genres"] == ["RPG"]
    assert out.get("steam_filled_fields") == ["developers"]
    assert out["header_image"] == "https://assets.nintendo.com/box.jpg"
    assert out["image_source"] == "nintendo"


def _legacy():
    return {
        "id": "1",
        "name": "Game",
        "store": "gog",
        "steam_appid": 10,
        "steam_review_percent": 80.0,
        "steam_review_count": 100,
        "genres": ["Action"],
        "release_date": "Store date",
        "developers": ["Old Dev"],
        "publishers": ["Old Pub"],
        "controller_support": "full",
        "metacritic_score": 88,
        "coop_online": True,
        "coop_local": False,
    }


def _cache_details(env, appid, data):
    env.write(f"cache/steam/appdetails/{appid}.json", {"success": True, "data": data})


def test_legacy_row_is_cleared_when_review_override_changes(env):
    _cache_details(env, 10, OLD)
    env.write("games_gog.json", {"games": [_legacy()]})
    env.write("cache/steam_review_map.json", {"gog:1": 10})
    env.overrides("none")
    assert env.run_reviews() == 0
    row = env.row()
    assert row["release_date"] == "Store date"
    for key in (
        "genres",
        "developers",
        "publishers",
        "controller_support",
        "metacritic_score",
        "coop_online",
        "coop_local",
    ):
        assert key not in row, key


def test_legacy_row_is_migrated_and_replaced_by_tags(env):
    _cache_details(env, 10, OLD)
    env.write("games_gog.json", {"games": [_legacy()]})
    env.write("cache/steam_review_map.json", {"gog:1": 10})
    assert env.run_tags() == 0
    row = env.row()
    assert "genres" in row.get("steam_filled_fields", [])
    assert "release_date" not in row.get("steam_filled_fields", [])

    env.write("cache/steam_review_map.json", {"gog:1": 20})
    assert env.run_tags() == 0
    row = env.row()
    assert row["genres"] == ["Puzzle"]
    assert row["developers"] == ["New Dev"]
    assert row["release_date"] == "Store date"
    assert row["coop_online"] is False


def test_legacy_row_changed_before_tags_run(env):
    _cache_details(env, 10, OLD)
    env.write("games_gog.json", {"games": [_legacy()]})
    env.write("cache/steam_review_map.json", {"gog:1": 20})
    assert env.run_tags() == 0
    row = env.row()
    assert row["genres"] == ["Puzzle"]
    assert row["coop_online"] is False


def test_override_without_reviews_keeps_tags_on_repeat_runs(env):
    env.reviews[20] = None
    env.write("games_gog.json", {"games": [{"id": "1", "name": "Game", "store": "gog", "steam_appid": 10}]})
    env.write("cache/steam_review_map.json", {"gog:1": 10})
    env.overrides(20)
    assert env.run_reviews() == 0
    assert env.row().get("steam_appid") == 20
    assert env.run_tags() == 0
    assert env.row()["genres"] == ["Puzzle"]
    assert env.run_reviews() == 0
    assert env.row().get("genres") == ["Puzzle"]


def test_clearing_override_survives_review_cache_loss(env):
    env.write("games_gog.json", {"games": [{"id": "1", "name": "Game", "store": "gog"}]})
    env.overrides(20)
    assert env.run_reviews() == 0
    assert env.row()["steam_appid"] == 20
    (env.root / "cache" / "steam_review_map.json").unlink()
    env.overrides()
    assert env.run_reviews() == 0
    row = env.row()
    assert row["steam_appid"] == 10
    assert row["steam_review_percent"] == 80.0


@pytest.mark.parametrize("content", [b"{broken", b"\xff\xfe", b"[]", b'{"personal": []}'])
def test_unreadable_personal_data_stops_enrichment(env, content):
    original = {"games": [{**_cached(), "steam_appid": 20, "steam_review_percent": 70}]}
    env.write("games_gog.json", original)
    env.write("cache/steam_review_map.json", {"gog:1": 20, "__overrides": {"gog:1": 20}})
    (env.root / "data" / "personal.json").write_bytes(content)
    assert env.run_reviews() == 1
    assert env.read("games_gog.json") == original


def test_fresh_steam_false_values_replace_cached_true():
    from fetchers.fetch_games import _build_game_row

    cached = {"appid": 1, "early_access": True, "coop_online": True, "coop_local": True}
    row = _build_game_row({"appid": 1, "name": "Game"}, NEW, None, None, cached_row=cached)
    assert row["early_access"] is False
    assert row["coop_online"] is False
    assert row["coop_local"] is False


@pytest.mark.parametrize(
    ("winner", "loser", "expected"),
    [
        (
            {"steam_review_percent": None, "steam_review_count": 0},
            {"steam_review_percent": 90, "steam_review_count": 500},
            (90, 500),
        ),
        (
            {"steam_review_percent": 0, "steam_review_count": 12},
            {"steam_review_percent": 90, "steam_review_count": 500},
            (0, 12),
        ),
        (
            {"steam_review_percent": 75, "steam_review_count": None},
            {"steam_review_percent": 90, "steam_review_count": 500},
            (75, None),
        ),
    ],
)
def test_review_percent_and_count_are_carried_together(winner, loser, expected):
    out = carry_enrichment(winner, loser)
    assert (out.get("steam_review_percent"), out.get("steam_review_count")) == expected
