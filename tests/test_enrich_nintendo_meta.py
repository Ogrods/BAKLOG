"""Offline tests for enrichers/enrich_nintendo_meta.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "nintendo_catalog_record.json"
BROTHERSHIP_RECORD: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))

AER_RECORD: dict[str, Any] = {
    "objectID": "7100019050",
    "nsuid": "70010000019050",
    "title": "AER Memories of Old",
    "urlKey": "aer-memories-of-old-switch",
    "releaseDate": "2019-08-28T00:00:00.000Z",
    "gameGenreLabels": ["Adventure"],
    "softwarePublisher": "Daedalic Entertainment",
    "playerCount": "Single player",
    "productImage": "store/software/switch/70010000019050/abc",
}

EGO_RECORD: dict[str, Any] = {
    "objectID": "7100099999",
    "nsuid": "70010000099999",
    "title": "Ego Protocol: Remastered",
    "urlKey": "ego-protocol-remastered-switch",
    "releaseDate": "2023-01-01T00:00:00.000Z",
    "gameGenreLabels": ["Puzzle"],
    "softwarePublisher": "Pixel Bug",
    "productImage": "store/software/switch/70010000099999/ego",
    "topLevelCategoryCode": "GAMES",
}


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from shared.profile_paths import DEFAULT_PROFILE_ID

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("shared.profile_paths.profile_root", lambda profile_id=None: tmp_path)
    monkeypatch.setattr("shared.profile_paths.get_active_profile_id", lambda: DEFAULT_PROFILE_ID)
    monkeypatch.setattr("auth.manager.get_active_profile_id", lambda: DEFAULT_PROFILE_ID)
    (tmp_path / "cache").mkdir()
    library = {
        "store": "nintendo",
        "games": [
            {
                "store": "nintendo",
                "id": "0100a0400dde0000",
                "application_id": "0100a0400dde0000",
                "name": "AER Memories of Old",
                "genres": ["Indie"],
                "release_date": "Aug 28, 2019",
                "header_image": "https://atum.test/aer_512",
                "library_image": "https://atum.test/aer_256",
                "tags": [],
            },
            {
                "store": "nintendo",
                "id": "0100bbbbbbbb0000",
                "application_id": "0100bbbbbbbb0000",
                "name": "Spellbreak",
                "genres": [],
                "tags": [],
            },
            {
                "store": "nintendo",
                "id": "tx-ego",
                "nintendo_id": "tx-ego",
                "name": "Ego Protocol: Remastered",
                "release_date": "2024-12-18",
                "genres": [],
                "tags": [],
            },
            {
                "store": "nintendo",
                "id": "tx-membership",
                "name": "Nintendo Switch Online individual membership",
                "genres": [],
                "tags": ["noise"],
            },
        ],
    }
    wishlist = {
        "store": "wishlist_nintendo",
        "games": [
            {
                "store": "wishlist",
                "wishlist_store": "nintendo",
                "id": "nintendo-70010000084613",
                "nintendo_product_id": "70010000084613",
                "name": "Mario & Luigi: Brothership",
                "genres": ["Games", "Nintendo Switch"],
                "header_image": None,
                "library_image": None,
                "tags": [],
            }
        ],
    }
    (tmp_path / "games_nintendo.json").write_text(json.dumps(library), encoding="utf-8")
    (tmp_path / "games_wishlist_nintendo.json").write_text(json.dumps(wishlist), encoding="utf-8")
    return tmp_path


@pytest.fixture
def enricher(monkeypatch: pytest.MonkeyPatch):
    sys.modules.pop("enrichers.enrich_nintendo_meta", None)
    import enrichers.enrich_nintendo_meta as mod

    calls: dict[str, list] = {"resolve": [], "fetch": [], "search": []}

    def fake_resolve(title_id, **_):
        calls["resolve"].append(title_id)
        return {"0100a0400dde0000": "70010000019050"}.get(title_id, False)

    def fake_fetch(skus, **_):
        calls["fetch"].append(sorted(skus))
        pool = {r["objectID"]: r for r in (BROTHERSHIP_RECORD, AER_RECORD)}
        return {s: pool[s] for s in skus if s in pool}

    def fake_search(name, **_):
        calls["search"].append(name)
        return EGO_RECORD if name.startswith("Ego Protocol") else None

    monkeypatch.setattr(mod, "resolve_nsuid", fake_resolve)
    monkeypatch.setattr(mod, "fetch_records", fake_fetch)
    monkeypatch.setattr(mod, "search_exact_title", fake_search)
    monkeypatch.setattr(mod, "RESOLVE_DELAY_SEC", 0)
    mod.calls = calls
    return mod


def _games(workspace: Path, name: str) -> dict[str, dict]:
    data = json.loads((workspace / name).read_text(encoding="utf-8"))
    return {g["id"]: g for g in data["games"]}


def test_enriches_library_and_wishlist_with_nintendo_winning(workspace: Path, enricher) -> None:
    assert enricher.main([]) == 0

    lib = _games(workspace, "games_nintendo.json")
    aer = lib["0100a0400dde0000"]
    assert aer["nintendo_nsuid"] == "70010000019050"
    assert aer["genres"] == ["Adventure"]
    assert aer["release_date"] == "2019-08-28"
    assert aer["publishers"] == ["Daedalic Entertainment"]
    assert aer["header_image"].startswith("https://assets.nintendo.com/image/upload/")
    assert aer["library_image"] == "https://atum.test/aer_256"
    assert aer["store_url"] == "https://www.nintendo.com/us/store/products/aer-memories-of-old-switch/"

    ego = lib["tx-ego"]
    assert ego["nintendo_nsuid"] == "70010000099999"
    assert ego["release_date"] == "2023-01-01"
    assert ego["nintendo_purchase_date"] == "2024-12-18"

    assert "nintendo_nsuid" not in lib["0100bbbbbbbb0000"]
    assert "nintendo_nsuid" not in lib["tx-membership"]
    assert "Nintendo Switch Online individual membership" not in enricher.calls["search"]

    wl = _games(workspace, "games_wishlist_nintendo.json")["nintendo-70010000084613"]
    assert wl["genres"] == ["Action", "RPG"]
    assert wl["release_date"] == "2024-11-07"
    assert wl["header_image"].startswith("https://assets.nintendo.com/")
    assert wl["library_image"] == BROTHERSHIP_RECORD["productImageSquare"]

    cache = json.loads((workspace / "cache" / "nintendo_catalog_map.json").read_text(encoding="utf-8"))
    assert cache["title_to_nsuid"]["0100a0400dde0000"] == "70010000019050"
    assert cache["title_to_nsuid"]["0100bbbbbbbb0000"] is False
    assert "nintendo:0100bbbbbbbb0000" in cache["no_match"]
    assert cache["rows_matched"] == 3
    assert cache["fetched_at"]


def test_second_run_skips_cached_misses_and_enriched_rows(workspace: Path, enricher) -> None:
    assert enricher.main([]) == 0
    enricher.calls["resolve"].clear()
    enricher.calls["fetch"].clear()
    enricher.calls["search"].clear()

    assert enricher.main([]) == 0
    assert enricher.calls["resolve"] == []
    assert enricher.calls["search"] == []
    assert enricher.calls["fetch"] == []

    assert enricher.main(["--retry-misses"]) == 0
    assert enricher.calls["resolve"] == ["0100bbbbbbbb0000"]


def test_dry_run_writes_nothing(workspace: Path, enricher) -> None:
    before = (workspace / "games_nintendo.json").read_text(encoding="utf-8")
    assert enricher.main(["--dry-run"]) == 0
    assert (workspace / "games_nintendo.json").read_text(encoding="utf-8") == before
    assert not (workspace / "cache" / "nintendo_catalog_map.json").exists()


def test_key_rejection_exits_1(workspace: Path, enricher, monkeypatch: pytest.MonkeyPatch) -> None:
    from clients.nintendo_catalog import NintendoCatalogKeyError

    def rejected(skus, **_):
        raise NintendoCatalogKeyError("key rejected")

    monkeypatch.setattr(enricher, "fetch_records", rejected)
    assert enricher.main([]) == 1
    lib = _games(workspace, "games_nintendo.json")
    assert "nintendo_nsuid" not in lib["0100a0400dde0000"]


def test_stores_filter_limits_to_wishlist(workspace: Path, enricher) -> None:
    assert enricher.main(["--stores", "wishlist"]) == 0
    assert enricher.calls["resolve"] == []
    lib = _games(workspace, "games_nintendo.json")
    assert "nintendo_nsuid" not in lib["0100a0400dde0000"]
