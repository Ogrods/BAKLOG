# ruff: noqa: F811
"""Store syncs and enrichment run in parallel lanes and must not lose each other's writes."""

from __future__ import annotations

import json
from pathlib import Path

from fetchers._base import catalog_file, load_existing_games, write_catalog_text, write_games_json
from tests.test_prerelease_0937_steam import env  # noqa: F401

REL = Path("games_gog.json")


def _write(rows):
    write_catalog_text(REL, json.dumps({"store": "gog", "game_count": len(rows), "games": rows}))


def _read():
    return json.loads(catalog_file(REL).read_text(encoding="utf-8"))["games"]


def test_store_sync_and_enrichment_use_independent_lanes():
    from shared.run_manager import RunManager

    manager = RunManager.__new__(RunManager)
    manager._queue = object()
    manager._enrich_queue = object()
    manager._internal_queue = object()
    assert manager._lane_queue("fetcher") is not manager._lane_queue("enrich")


def test_store_sync_keeps_enrichment_written_during_sync(env):
    env.write(str(REL), {"games": [{"id": "1", "name": "A", "playtime_minutes": 1, "steam_review_percent": 70}]})
    rows = _read()
    env.write(
        str(REL),
        {"games": [{"id": "1", "name": "A", "playtime_minutes": 1, "hltb_main_hours": 9}]},
    )
    rows[0]["playtime_minutes"] = 5
    rows.append({"id": "2", "name": "B"})
    _write(rows)
    out = env.read(str(REL))["games"]
    assert out[0]["playtime_minutes"] == 5
    assert out[0]["hltb_main_hours"] == 9
    assert "steam_review_percent" not in out[0]
    assert [r["id"] for r in out] == ["1", "2"]


def test_enrichment_keeps_store_changes_across_repeated_writes(env):
    env.write(
        str(REL),
        {"games": [{"id": "1", "name": "A", "playtime_minutes": 1}, {"id": "2", "name": "B"}]},
    )
    rows = _read()
    env.write(
        str(REL),
        {"games": [{"id": "1", "name": "A", "playtime_minutes": 8}, {"id": "3", "name": "C"}]},
    )
    rows[0]["hltb_main_hours"] = 4
    _write(rows)
    rows[0]["coop_online"] = True
    _write(rows)
    out = env.read(str(REL))
    assert [r["id"] for r in out["games"]] == ["1", "3"]
    assert out["game_count"] == 2
    assert out["games"][0]["playtime_minutes"] == 8
    assert out["games"][0]["hltb_main_hours"] == 4
    assert out["games"][0]["coop_online"] is True


def test_shared_loader_and_writer_merge_concurrent_changes(env):
    env.write("games_itch.json", {"games": [{"id": "1", "name": "A"}]})
    existing = load_existing_games(Path("games_itch.json"))
    env.write("games_itch.json", {"games": [{"id": "1", "name": "A", "metacritic_score": 88}]})
    existing["1"]["playtime_minutes"] = 3
    write_games_json(Path("games_itch.json"), store="itch", games=list(existing.values()))
    assert env.row("games_itch.json") == {
        "id": "1",
        "name": "A",
        "playtime_minutes": 3,
        "metacritic_score": 88,
    }


def test_unchanged_catalog_and_fresh_read_write_as_given(env):
    env.write(str(REL), {"games": [{"id": "1", "name": "A"}]})
    rows = _read()
    _write(rows)
    env.write(str(REL), {"games": [{"id": "2", "name": "B"}]})
    rows = _read()
    _write(rows)
    assert env.read(str(REL))["games"] == [{"id": "2", "name": "B"}]
