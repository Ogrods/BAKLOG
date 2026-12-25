"""Steam match overrides, wishlist map keys, and review-queue robustness."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

import enrichers.enrich_steam_reviews as enrich
from shared.review_freshness import (
    CHECKED_AT_FIELD,
    FETCHED_AT_FIELD,
    is_stale,
    mark_review_checked,
    stalest_rows,
)
from shared.steam_match import (
    migrate_legacy_wishlist_keys,
    steam_map_key,
)
from shared.wishlist_keys import WISHLIST_ID_RULES


def _setup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    rows: list[dict],
    *,
    name: str = "games_gog.json",
    mapping: dict | None = None,
    overrides: dict | None = None,
    argv: list[str] | None = None,
) -> tuple[Path, Path]:
    cat = tmp_path / name
    cat.write_text(json.dumps({"games": rows}), encoding="utf-8")
    map_path = tmp_path / "steam_review_map.json"
    map_path.write_text(json.dumps(mapping or {}), encoding="utf-8")
    monkeypatch.setattr(
        enrich, "catalog_file", lambda rel: cat if rel.name == name else tmp_path / f"x-{rel.name}"
    )
    monkeypatch.setattr(enrich, "write_catalog_text", lambda rel, text: cat.write_text(text, encoding="utf-8"))
    monkeypatch.setattr(enrich, "mapping_file", lambda: map_path)
    monkeypatch.setattr(enrich, "steam_appids_by_id", lambda: set())
    monkeypatch.setattr(enrich, "load_steam_match_overrides", lambda: dict(overrides or {}))
    monkeypatch.setattr(enrich, "resolve_env", lambda *a, **k: "")
    monkeypatch.setattr(enrich, "load_dotenv", lambda: None)
    store = name.removeprefix("games_").removesuffix(".json")
    monkeypatch.setattr(sys, "argv", ["enrich_steam_reviews.py", "--stores", store, "--refresh-stale", "0"])
    return cat, map_path


class _Steam:
    def __init__(self, scores: dict[int, float] | None = None) -> None:
        self.scores = scores or {}
        self.calls: list[int] = []

    def get_review_summary(self, appid: int, refresh: bool = False) -> dict:
        self.calls.append(appid)
        if appid not in self.scores:
            raise RuntimeError("boom")
        return {
            "percent_positive": self.scores[appid],
            "total_reviews": 500,
            "review_score_desc": "Very Positive",
            "fetched_at": datetime.now(UTC).isoformat(),
        }


def _run(steam: _Steam) -> int:
    with patch.object(enrich, "SteamClient", lambda **k: steam):
        return enrich.main()


def _rows(cat: Path) -> dict:
    return {r["id"]: r for r in json.loads(cat.read_text(encoding="utf-8"))["games"]}


def test_wishlist_map_key_matches_dashboard_rules_for_every_store() -> None:
    rows = {
        "wishlist_gog": ({"id": 1413488655}, "wishlist:gog-1413488655"),
        "wishlist_epic": ({"id": "epic-ns:offer"}, "wishlist:epic-ns:offer"),
        "wishlist_psn": ({"id": "psn-9"}, "wishlist:psn-9"),
        "wishlist_ubisoft": ({"id": "ubisoft-9"}, "wishlist:ubisoft-9"),
        "wishlist_xbox": ({"id": "xbox-9"}, "wishlist:xbox-9"),
        "wishlist_nintendo": ({"id": "nintendo-9"}, "wishlist:nintendo-9"),
        "wishlist_humble": ({"id": "humble-9"}, "wishlist:humble-9"),
    }
    assert len(rows) == len(WISHLIST_ID_RULES) - 1  # every non-Steam wishlist store
    for store, (row, expected) in rows.items():
        assert steam_map_key(store, row) == expected
    assert steam_map_key("gog", {"id": "7"}) == "gog:7"


def test_legacy_gog_wishlist_keys_migrate_without_touching_other_entries() -> None:
    mapping = {"wishlist:1413488655": 1875580, "wishlist:gog-2": 5, "gog:1": 9}
    moved = migrate_legacy_wishlist_keys(
        mapping, "wishlist_gog", [{"id": 1413488655}, {"id": 2}]
    )
    assert moved == 1
    assert mapping == {"wishlist:gog-1413488655": 1875580, "wishlist:gog-2": 5, "gog:1": 9}


def test_integer_override_replaces_wrong_match_and_fills(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cat, map_path = _setup(
        monkeypatch,
        tmp_path,
        [
            {
                "id": "1",
                "name": "Port",
                "steam_appid": 10,
                "steam_review_percent": 40,
                "steam_review_count": 900,
                "steam_review_desc": "Mixed",
                FETCHED_AT_FIELD: "2026-12-01T00:00:00+00:00",
                "metacritic_score": 55,
                "steam_tags_appid": 10,
                "steam_filled_fields": ["genres", "metacritic_score"],
                "genres": ["Wrong"],
            }
        ],
        overrides={"gog:1": 20},
    )
    assert _run(_Steam({20: 91.0})) == 0
    row = _rows(cat)["1"]
    assert row["steam_appid"] == 20
    assert row["steam_review_percent"] == 91.0
    assert "metacritic_score" not in row
    assert "genres" not in row
    mapping = json.loads(map_path.read_text(encoding="utf-8"))
    assert mapping["gog:1"] == 20
    assert mapping["__overrides"] == {"gog:1": 20}


def test_failed_fetch_after_override_does_not_keep_old_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cat, _ = _setup(
        monkeypatch,
        tmp_path,
        [{"id": "1", "name": "Port", "steam_appid": 10, "steam_review_percent": 40, "steam_review_count": 900}],
        overrides={"gog:1": 20},
    )
    assert _run(_Steam({})) == 0
    row = _rows(cat)["1"]
    assert row["steam_review_percent"] is None
    assert row["steam_review_count"] is None
    assert row["steam_appid"] is None


def test_none_override_clears_steam_derived_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cat, map_path = _setup(
        monkeypatch,
        tmp_path,
        [
            {
                "id": "1",
                "name": "Port",
                "steam_appid": 10,
                "steam_review_percent": 90,
                "metacritic_score": 88,
                "image_source": "steam_search",
                "header_image": "h",
                "library_image": "l",
            }
        ],
        overrides={"gog:1": "none"},
    )
    assert _run(_Steam()) == 0
    row = _rows(cat)["1"]
    assert row["steam_review_percent"] is None
    assert "metacritic_score" not in row
    assert row["header_image"] is None and row["image_source"] is None
    assert json.loads(map_path.read_text(encoding="utf-8"))["gog:1"] == 0


def test_removing_override_returns_row_to_automatic_matching(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cat, map_path = _setup(
        monkeypatch,
        tmp_path,
        [{"id": "1", "name": "Port", "steam_appid": 20, "steam_review_percent": 91}],
        mapping={"gog:1": 20, "__overrides": {"gog:1": 20}},
        overrides={},
    )
    monkeypatch.setattr(enrich, "search_appid", lambda name: (30, 1))
    assert _run(_Steam({30: 77.0})) == 0
    row = _rows(cat)["1"]
    assert row["steam_appid"] == 30
    assert row["steam_review_percent"] == 77.0
    mapping = json.loads(map_path.read_text(encoding="utf-8"))
    assert mapping["gog:1"] == 30
    assert "__overrides" not in mapping


def test_removing_none_override_clears_the_no_match_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cat, map_path = _setup(
        monkeypatch,
        tmp_path,
        [{"id": "1", "name": "Port"}],
        mapping={"gog:1": 0, "__overrides": {"gog:1": "none"}},
        overrides={},
    )
    monkeypatch.setattr(enrich, "search_appid", lambda name: (40, 1))
    assert _run(_Steam({40: 66.0})) == 0
    assert _rows(cat)["1"]["steam_review_percent"] == 66.0
    assert json.loads(map_path.read_text(encoding="utf-8"))["gog:1"] == 40


def test_search_failure_is_not_cached_as_no_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _cat, map_path = _setup(monkeypatch, tmp_path, [{"id": "1", "name": "Port"}])

    def fail(name: str) -> tuple[int | None, int]:
        raise enrich.SearchFailed("HTTP 429")

    monkeypatch.setattr(enrich, "search_appid", fail)
    assert _run(_Steam()) == 0
    assert "gog:1" not in json.loads(map_path.read_text(encoding="utf-8"))


def test_search_failures_stop_further_searches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"id": str(i), "name": f"Game {i}"} for i in range(12)]
    _setup(monkeypatch, tmp_path, rows)
    calls: list[str] = []

    def fail(name: str) -> tuple[int | None, int]:
        calls.append(name)
        raise enrich.SearchFailed("offline")

    monkeypatch.setattr(enrich, "search_appid", fail)
    assert _run(_Steam()) == 0
    assert len(calls) == enrich.MAX_SEARCH_FAILURES


def test_stale_refresh_uses_override_not_embedded_humble_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cat, _ = _setup(
        monkeypatch,
        tmp_path,
        [
            {
                "id": "1",
                "name": "Bundle Game",
                "humble_steam_app_id": 111,
                "steam_appid": 222,
                "steam_review_percent": 50,
            }
        ],
        name="games_humble.json",
        mapping={"humble:1": 222, "__overrides": {"humble:1": 222}},
        overrides={"humble:1": 222},
    )
    monkeypatch.setattr(sys, "argv", ["enrich_steam_reviews.py", "--stores", "humble", "--refresh-stale", "10"])
    steam = _Steam({222: 88.0, 111: 12.0})
    assert _run(steam) == 0
    assert steam.calls == [222]
    assert _rows(cat)["1"]["steam_review_percent"] == 88.0


def test_failed_refresh_leaves_the_stale_queue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cat, _ = _setup(
        monkeypatch,
        tmp_path,
        [{"id": "1", "name": "Flaky", "steam_appid": 5, "steam_review_percent": 70}],
        mapping={"gog:1": 5},
    )
    monkeypatch.setattr(sys, "argv", ["enrich_steam_reviews.py", "--stores", "gog", "--refresh-stale", "10"])
    assert _run(_Steam({})) == 0
    row = _rows(cat)["1"]
    assert row["steam_review_percent"] == 70
    assert row[CHECKED_AT_FIELD]
    assert not is_stale(row)


def test_checked_at_defers_retry_but_not_forever() -> None:
    now = datetime(2026, 12, 24, tzinfo=UTC)
    old = (now - timedelta(days=90)).isoformat()
    row = {"steam_review_percent": 80, "steam_appid": 1, FETCHED_AT_FIELD: old}
    assert is_stale(row, now=now)
    mark_review_checked(row, now=now - timedelta(days=1))
    assert not is_stale(row, now=now)
    assert is_stale(row, now=now + timedelta(days=5))
    assert stalest_rows([row], lambda r: r["steam_appid"], now=now) == []


def test_stale_budget_is_shared_across_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gog = tmp_path / "games_gog.json"
    wish = tmp_path / "games_wishlist_psn.json"
    gog.write_text(
        json.dumps(
            {
                "games": [
                    {"id": f"g{i}", "name": f"G{i}", "steam_appid": 100 + i, "steam_review_percent": 50}
                    for i in range(6)
                ]
            }
        ),
        encoding="utf-8",
    )
    wish.write_text(
        json.dumps(
            {
                "games": [
                    {"id": "psn-1", "name": "W1", "steam_appid": 900, "steam_review_percent": 50},
                    {"id": "psn-2", "name": "W2", "steam_appid": 901, "steam_review_percent": 50},
                ]
            }
        ),
        encoding="utf-8",
    )
    files = {"games_gog.json": gog, "games_wishlist_psn.json": wish}
    map_path = tmp_path / "steam_review_map.json"
    map_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(enrich, "catalog_file", lambda rel: files.get(rel.name, tmp_path / f"x-{rel.name}"))
    monkeypatch.setattr(
        enrich, "write_catalog_text", lambda rel, text: files[rel.name].write_text(text, encoding="utf-8")
    )
    monkeypatch.setattr(enrich, "mapping_file", lambda: map_path)
    monkeypatch.setattr(enrich, "steam_appids_by_id", lambda: set())
    monkeypatch.setattr(enrich, "load_steam_match_overrides", lambda: {})
    monkeypatch.setattr(enrich, "resolve_env", lambda *a, **k: "")
    monkeypatch.setattr(enrich, "load_dotenv", lambda: None)
    monkeypatch.setattr(
        sys, "argv", ["enrich_steam_reviews.py", "--stores", "gog", "wishlist_psn", "--refresh-stale", "4"]
    )
    steam = _Steam({**{100 + i: 80.0 for i in range(6)}, 900: 80.0, 901: 80.0})
    assert _run(steam) == 0
    # 4 slots over 2 files: library takes its share (2), wishlist gets the rest (2).
    assert sorted(c for c in steam.calls if c >= 900) == [900, 901]
    assert len([c for c in steam.calls if c < 900]) == 2
