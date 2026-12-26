"""Cloud merge imports replace Steam metadata that the remote catalog cleared."""

from shared.cloud_mirror import _merge_catalog_docs


def _local():
    return {
        "id": "1",
        "store": "gog",
        "name": "Game",
        "steam_appid": 10,
        "steam_review_percent": 80,
        "steam_tags_appid": 10,
        "steam_filled_fields": ["genres", "developers"],
        "genres": ["Action"],
        "developers": ["Old Dev"],
        "release_date": "Store date",
        "coop_online": True,
        "coop_local": False,
        "metacritic_score": 88,
        "protondb_tier": "gold",
        "hltb_main_hours": 12,
    }


def test_cloud_merge_removes_cleared_steam_metadata():
    remote = {
        "id": "1",
        "store": "gog",
        "name": "Game",
        "steam_appid": None,
        "steam_review_percent": None,
        "release_date": "Store date",
    }
    out = _merge_catalog_docs({"games": [_local()]}, {"games": [remote]}, filename="games_gog.json")
    row = out["games"][0]
    for key in (
        "steam_tags_appid",
        "steam_filled_fields",
        "genres",
        "developers",
        "coop_online",
        "coop_local",
        "metacritic_score",
        "protondb_tier",
    ):
        assert key not in row, key
    assert row["release_date"] == "Store date"
    assert row["hltb_main_hours"] == 12


def test_cloud_merge_replaces_metadata_from_previous_match():
    remote = {
        "id": "1",
        "store": "gog",
        "name": "Game",
        "steam_appid": 20,
        "steam_tags_appid": 20,
        "steam_filled_fields": ["genres"],
        "genres": ["Puzzle"],
    }
    row = _merge_catalog_docs(
        {"games": [_local()]}, {"games": [remote]}, filename="games_gog.json"
    )["games"][0]
    assert row["genres"] == ["Puzzle"]
    assert row["steam_filled_fields"] == ["genres"]
    assert "developers" not in row
    assert "metacritic_score" not in row


def test_cloud_merge_keeps_local_enrichment_for_same_match():
    remote = {"id": "1", "store": "gog", "name": "Renamed", "steam_appid": 10}
    row = _merge_catalog_docs(
        {"games": [_local()]}, {"games": [remote]}, filename="games_gog.json"
    )["games"][0]
    assert row["name"] == "Renamed"
    assert row["genres"] == ["Action"]
    assert row["metacritic_score"] == 88
