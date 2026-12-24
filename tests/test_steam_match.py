"""Tests for shared/steam_match.py — Steam title matching helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shared.steam_match import (
    appid_from_steam_url,
    close_enough_title,
    normalize_title,
    pick_appid,
    search_title_variants,
    strip_giveaway_decorations,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Detroit: Become Human Digital Deluxe Edition", ["Detroit: Become Human"]),
        ("Dishonored - Definitive Edition", ["Dishonored"]),
        ("THIEF: Definitive Edition", ["THIEF"]),
        ("Gone Home: Console Edition", ["Gone Home"]),
        ("Moonscars Trophies", ["Moonscars"]),
        ("THE KING OF FIGHTERS XV Standard Edition", ["THE KING OF FIGHTERS XV"]),
        ("Warhammer: Chaosbane Slayer Edition", ["Warhammer: Chaosbane"]),
        ("Batman: Arkham Knight Game of the Year Edition", ["Batman: Arkham Knight"]),
        ("Hades (PS5)", ["Hades"]),
        ("Celeste Nintendo Switch Edition", ["Celeste"]),
        ("Cyberpunk 2077 PS5", ["Cyberpunk 2077"]),
        ("STAR WARS\u2122 Jedi Knight: Dark Forces II", ["STAR WARS Jedi Knight: Dark Forces II"]),
        ("Hollow Knight", []),
        ("Dark Souls Remastered", []),
        ("Faraway: Director's Cut", []),
        ("", []),
    ],
)
def test_search_title_variants(raw: str, expected: list[str]) -> None:
    assert search_title_variants(raw) == expected


def test_cleaned_variant_still_rejects_sequels() -> None:
    items = [{"id": 2, "name": "Death Stranding 2: On the Beach"}]
    (term,) = search_title_variants("Death Stranding Digital Deluxe Edition")
    assert term == "Death Stranding"
    assert pick_appid(items, term) is None

_STRIP_VECTORS = json.loads(
    (Path(__file__).parent / "fixtures" / "giveaway_title_strip.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize("case", _STRIP_VECTORS, ids=lambda c: c["input"] or "<empty>")
def test_strip_giveaway_decorations_matches_shared_vectors(case: dict) -> None:
    """Parity with js/claimable.js + admin/claims-workspace.js (same fixture)."""
    assert strip_giveaway_decorations(case["input"]) == case["expected"]


def test_strip_giveaway_decorations_steam_suffix() -> None:
    raw = "Remothered: Tormented Fathers (Steam) Giveaway"
    assert strip_giveaway_decorations(raw) == "Remothered: Tormented Fathers"


def test_strip_giveaway_decorations_trailing_giveaway() -> None:
    assert strip_giveaway_decorations("Some Game Giveaway") == "Some Game"


def test_appid_from_steam_url() -> None:
    assert appid_from_steam_url("https://store.steampowered.com/app/12345/Game/") == 12345
    assert appid_from_steam_url("https://www.gamerpower.com/open/foo") is None


def test_pick_appid_exact_match() -> None:
    items = [{"id": 42, "name": "Portal 2"}]
    assert pick_appid(items, "Portal 2") == 42


def test_pick_appid_close_enough() -> None:
    items = [{"id": 99, "name": "Control Ultimate Edition"}]
    assert pick_appid(items, "Control") == 99


def test_pick_appid_rejects_sequel() -> None:
    items = [{"id": 2, "name": "Death Stranding 2 On The Beach"}]
    assert pick_appid(items, "Death Stranding") is None


def test_close_enough_title_sequel_guard() -> None:
    assert close_enough_title(
        normalize_title("death stranding"),
        normalize_title("death stranding 2 on beach"),
    ) is False
    assert close_enough_title(
        normalize_title("death stranding 2"),
        normalize_title("death stranding 2 on beach"),
    ) is True
