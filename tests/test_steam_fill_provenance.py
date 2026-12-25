"""Provenance for Steam-derived fill-if-missing fields (undo a wrong Steam match)."""

from __future__ import annotations

from clients.steam_metadata import (
    STEAM_FILLED_FIELDS_FIELD,
    STEAM_TAGS_APPID_FIELD,
    apply_enrichment_to_row,
    clear_steam_filled_fields,
    record_steam_fill,
)


def _enrich(row: dict, appid: int, enrichment: dict) -> None:
    before = dict(row)
    apply_enrichment_to_row(row, enrichment)
    record_steam_fill(row, before, appid)


def test_clear_removes_only_what_steam_filled():
    row = {"id": "1", "genres": ["Puzzle"], "developers": []}
    _enrich(
        row,
        42,
        {
            "genres": ["Action"],
            "developers": ["Wrong Studio"],
            "metacritic_score": 91,
            "coop_online": True,
        },
    )
    # Store-provided genres survive the fill; developers and Metacritic came from Steam.
    assert row["genres"] == ["Puzzle"]
    assert row[STEAM_TAGS_APPID_FIELD] == 42
    assert set(row[STEAM_FILLED_FIELDS_FIELD]) == {"developers", "metacritic_score"}

    clear_steam_filled_fields(row)
    assert row["genres"] == ["Puzzle"]
    for key in ("developers", "metacritic_score", "coop_online", STEAM_TAGS_APPID_FIELD, STEAM_FILLED_FIELDS_FIELD):
        assert key not in row


def test_same_match_accumulates_and_new_match_resets():
    row = {"id": "1"}
    _enrich(row, 7, {"genres": ["RPG"]})
    _enrich(row, 7, {"genres": ["RPG"], "developers": ["Studio"]})
    assert set(row[STEAM_FILLED_FIELDS_FIELD]) == {"genres", "developers"}

    clear_steam_filled_fields(row)
    _enrich(row, 8, {"release_date": "2020-01-01"})
    assert row[STEAM_TAGS_APPID_FIELD] == 8
    assert row[STEAM_FILLED_FIELDS_FIELD] == ["release_date"]


def test_clear_drops_metacritic_on_rows_without_provenance():
    row = {"id": "1", "metacritic_score": 80, "developers": ["Kept"]}
    clear_steam_filled_fields(row)
    assert "metacritic_score" not in row
    assert row["developers"] == ["Kept"]
