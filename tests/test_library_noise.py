"""Parity tests for shared/library_noise.py."""

from __future__ import annotations

from shared.library_noise import (
    catalog_game_count,
    edition_title_join_key,
    is_catalog_noise_row,
    is_nintendo_noise_row,
    maybe_tag_library_noise_row,
    should_auto_hide_by_title,
    should_auto_hide_epic_title,
    should_auto_hide_psn_title,
)


def test_streaming_and_voucher_titles_auto_hide() -> None:
    assert should_auto_hide_by_title("YouTube")
    assert should_auto_hide_by_title("Hulu")
    assert should_auto_hide_by_title("Freedom to buy games")


def test_nintendo_extras_auto_hide() -> None:
    assert should_auto_hide_by_title("Sonic Digital Art Book")
    assert should_auto_hide_by_title("Persona 5 Royal Picaro Set")


def test_real_games_stay_visible() -> None:
    assert not should_auto_hide_by_title("Wallpaper Engine")
    assert not should_auto_hide_by_title("Costume Quest")
    assert not should_auto_hide_by_title("Hades")
    assert not should_auto_hide_by_title("ARK: Ragnarok")


def test_edition_dedupe_key_not_noise() -> None:
    deluxe = edition_title_join_key("Samba de Amigo: Party Central Digital Deluxe Edition")
    base = edition_title_join_key("Samba de Amigo: Party Central")
    assert deluxe == base
    assert not should_auto_hide_by_title("Skyrim Special Edition")


def test_nintendo_dlc_without_app_is_noise() -> None:
    assert is_nintendo_noise_row({"name": "Bonus Pack", "tags": ["dlc"]})


def test_nintendo_dlc_with_app_is_not_noise_by_metadata() -> None:
    row = {
        "name": "Expansion",
        "tags": ["dlc"],
        "has_nx_application": True,
    }
    assert not is_nintendo_noise_row(row)


def test_maybe_tag_library_noise_row() -> None:
    row = {"store": "epic", "name": "YouTube", "tags": []}
    assert maybe_tag_library_noise_row(row, "epic")
    assert row["tags"] == ["noise"]
    assert is_catalog_noise_row(row)


def test_catalog_game_count_excludes_noise() -> None:
    games = [
        {"name": "Hades", "tags": []},
        {"name": "YouTube", "tags": ["noise"]},
    ]
    assert catalog_game_count(games) == 1


def test_new_app_and_store_specific_noise_titles() -> None:
    assert should_auto_hide_by_title("PeacockTV")
    assert should_auto_hide_by_title("Media Player")
    assert should_auto_hide_by_title("4 YoRHa")
    assert not should_auto_hide_by_title("NFL")
    assert not should_auto_hide_by_title("NBA")
    assert should_auto_hide_psn_title("NFL")
    assert should_auto_hide_psn_title("NBA")
    assert not should_auto_hide_psn_title("NBA 2K25")
    assert not should_auto_hide_by_title("PAC-MAN WORLD Re-PAC Chrome Noir Chogokin skin")
    assert should_auto_hide_psn_title("PAC-MAN WORLD Re-PAC Chrome Noir Chogokin skin")
    assert not should_auto_hide_by_title("Godfall Deluxe Upgrade")
    assert should_auto_hide_psn_title("Godfall Deluxe Upgrade")
    assert not should_auto_hide_by_title("Map Pack")
    assert should_auto_hide_epic_title("Map Pack")


def test_maybe_tag_epic_map_pack() -> None:
    row = {"store": "epic", "name": "Map Pack", "tags": []}
    assert maybe_tag_library_noise_row(row, "epic")
    assert row["tags"] == ["noise"]


def test_maybe_tag_clears_stale_noise_when_rules_no_longer_match() -> None:
    row = {"store": "epic", "name": "Hades", "tags": ["noise", "action"]}
    assert maybe_tag_library_noise_row(row, "epic") is False
    assert row["tags"] == ["action"]
