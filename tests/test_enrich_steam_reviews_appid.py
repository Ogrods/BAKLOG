"""steam_appid persistence from Steam review enrichment."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import enrichers.enrich_steam_reviews as enrich


def _install_catalog_fakes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, gog_path: Path, map_path: Path
) -> None:
    def fake_catalog(rel: Path) -> Path:
        if rel.name == "games_gog.json":
            return gog_path
        if rel.name == "games_steam.json":
            return tmp_path / "games_steam.json"
        return tmp_path / f"missing-{rel.name}"

    (tmp_path / "games_steam.json").write_text(
        json.dumps({"games": []}, indent=2), encoding="utf-8"
    )
    monkeypatch.setattr(enrich, "catalog_file", fake_catalog)
    monkeypatch.setattr(
        enrich, "write_catalog_text", lambda rel, text: gog_path.write_text(text, encoding="utf-8")
    )
    monkeypatch.setattr(enrich, "mapping_file", lambda: map_path)
    monkeypatch.setattr(enrich, "steam_appids_by_id", lambda: set())
    monkeypatch.setattr(enrich, "load_steam_match_overrides", lambda: {})
    monkeypatch.setattr(enrich, "resolve_env", lambda *a, **k: "")
    monkeypatch.setattr(enrich, "load_dotenv", lambda: None)
    monkeypatch.setattr(sys, "argv", ["enrich_steam_reviews.py", "--stores", "gog"])


def test_reviews_enrich_writes_steam_appid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gog_path = tmp_path / "games_gog.json"
    gog_path.write_text(
        json.dumps(
            {
                "games": [
                    {
                        "id": "1207659013",
                        "name": "Treasure Adventure Game",
                    }
                ]
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    map_path = tmp_path / "steam_review_map.json"
    map_path.write_text(json.dumps({"gog:1207659013": 863940}, indent=2), encoding="utf-8")
    _install_catalog_fakes(monkeypatch, tmp_path, gog_path, map_path)

    class FakeSteam:
        def get_review_summary(self, appid: int, refresh: bool = False) -> dict:
            assert appid == 863940
            return {
                "percent_positive": 88.7,
                "total_reviews": 53,
                "review_score_desc": "Very Positive",
            }

    with patch.object(enrich, "SteamClient", lambda **k: FakeSteam()):
        rc = enrich.main()
    assert rc == 0
    row = json.loads(gog_path.read_text(encoding="utf-8"))["games"][0]
    assert row["steam_appid"] == 863940
    assert row["steam_review_percent"] == 88.7


def test_reviews_enrich_covers_non_steam_wishlists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wish_path = tmp_path / "games_wishlist_gog.json"
    wish_path.write_text(
        json.dumps(
            {
                "games": [
                    {
                        "id": 1413488655,
                        "store": "wishlist",
                        "wishlist_store": "gog",
                        "name": "Mina the Hollower",
                        "steam_appid": 1875580,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    map_path = tmp_path / "steam_review_map.json"
    map_path.write_text("{}", encoding="utf-8")
    _install_catalog_fakes(monkeypatch, tmp_path, wish_path, map_path)
    monkeypatch.setattr(
        enrich,
        "catalog_file",
        lambda rel: wish_path if rel.name == "games_wishlist_gog.json" else tmp_path / f"missing-{rel.name}",
    )
    monkeypatch.setattr(sys, "argv", ["enrich_steam_reviews.py", "--stores", "wishlist_gog"])
    monkeypatch.setattr(
        enrich, "steam_search", lambda name: pytest.fail("embedded steam_appid should skip search")
    )

    class FakeSteam:
        def get_review_summary(self, appid: int, refresh: bool = False) -> dict:
            assert appid == 1875580
            return {"percent_positive": 91.0, "total_reviews": 400, "review_score_desc": "Very Positive"}

    with patch.object(enrich, "SteamClient", lambda **k: FakeSteam()):
        assert enrich.main() == 0
    row = json.loads(wish_path.read_text(encoding="utf-8"))["games"][0]
    assert row["steam_review_percent"] == 91.0
    mapping = json.loads(map_path.read_text(encoding="utf-8"))
    # Dashboard key for GOG wishlist rows carries the gog- prefix.
    assert mapping["wishlist:gog-1413488655"] == 1875580
    assert "wishlist:1413488655" not in mapping


def test_wishlist_refetch_keeps_enriched_scores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import fetchers._base as base

    prior = tmp_path / "games_wishlist_psn.json"
    prior.write_text(
        json.dumps(
            {
                "games": [
                    {
                        "id": "psn-1",
                        "name": "Black Myth: Wukong",
                        "steam_appid": 2358720,
                        "steam_review_percent": 96.0,
                        "steam_review_count": 900000,
                        "metacritic_score": 81,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(base, "catalog_file", lambda rel: tmp_path / rel.name)
    fresh = [
        {"id": "psn-1", "name": "Black Myth: Wukong", "steam_review_percent": None},
        {"id": "psn-2", "name": "New Wish", "steam_review_percent": None},
    ]
    out = base.carry_enrichment_from_catalog(fresh, Path("games_wishlist_psn.json"))
    assert out[0]["steam_review_percent"] == 96.0
    assert out[0]["steam_appid"] == 2358720
    assert out[0]["metacritic_score"] == 81
    assert out[1]["steam_review_percent"] is None
    assert base.carry_enrichment_from_catalog(fresh, Path("nope.json")) == fresh


def test_reviews_enrich_backfills_appid_when_reviews_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gog_path = tmp_path / "games_gog.json"
    gog_path.write_text(
        json.dumps(
            {
                "games": [
                    {
                        "id": "1207659013",
                        "name": "Treasure Adventure Game",
                        "steam_review_percent": 88.7,
                        "steam_review_count": 53,
                        "steam_review_desc": "Very Positive",
                    }
                ]
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    map_path = tmp_path / "steam_review_map.json"
    map_path.write_text(json.dumps({"gog:1207659013": 863940}, indent=2), encoding="utf-8")
    _install_catalog_fakes(monkeypatch, tmp_path, gog_path, map_path)

    monkeypatch.setattr(
        sys, "argv", ["enrich_steam_reviews.py", "--stores", "gog", "--refresh-stale", "0"]
    )

    class FakeSteam:
        def get_review_summary(self, appid: int, refresh: bool = False) -> dict:
            raise AssertionError("should not fetch reviews when already present")

    with patch.object(enrich, "SteamClient", lambda **k: FakeSteam()):
        rc = enrich.main()
    assert rc == 0
    row = json.loads(gog_path.read_text(encoding="utf-8"))["games"][0]
    assert row["steam_appid"] == 863940


def test_reviews_enrich_honors_no_steam_match_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gog_path = tmp_path / "games_gog.json"
    gog_path.write_text(
        json.dumps(
            {"games": [{"id": "1", "name": "Wrong Match", "steam_appid": 10, "steam_review_percent": 90}]},
            indent=2,
        ),
        encoding="utf-8",
    )
    map_path = tmp_path / "steam_review_map.json"
    map_path.write_text("{}", encoding="utf-8")
    _install_catalog_fakes(monkeypatch, tmp_path, gog_path, map_path)
    monkeypatch.setattr(enrich, "load_steam_match_overrides", lambda: {"gog:1": "none"})
    monkeypatch.setattr(sys, "argv", ["enrich_steam_reviews.py", "--stores", "gog", "--refresh-stale", "0"])

    class FakeSteam:
        def get_review_summary(self, appid: int, refresh: bool = False) -> dict:
            raise AssertionError("override none must skip Steam")

    with patch.object(enrich, "SteamClient", lambda **k: FakeSteam()):
        assert enrich.main() == 0
    row = json.loads(gog_path.read_text(encoding="utf-8"))["games"][0]
    assert row.get("steam_review_percent") in (None, 0) or "steam_review_percent" not in row
