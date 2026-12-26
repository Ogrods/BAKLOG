"""Steam library/wishlist fetchers keep review scores fresh under --only-new."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

import fetchers.fetch_games as fetch_games
import fetchers.fetch_wishlist as fetch_wishlist
from shared.review_freshness import CHECKED_AT_FIELD, FETCHED_AT_FIELD


def _summary(pct: float) -> dict:
    return {
        "percent_positive": pct,
        "total_reviews": 1200,
        "review_score_desc": "Very Positive",
        "fetched_at": datetime.now(UTC).isoformat(),
    }


def _games_catalog(tmp_path: Path, rows: list[dict]) -> Path:
    path = tmp_path / "games_steam.json"
    path.write_text(json.dumps({"games": rows, "game_count": len(rows)}), encoding="utf-8")
    return path


def _run_games(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, catalog: Path, steam: MagicMock, *argv: str) -> int:
    monkeypatch.setattr(fetch_games, "resolve_env", lambda key, **_: "x" if key == "STEAM_API_KEY" else "7656")
    monkeypatch.setattr(
        fetch_games, "catalog_file", lambda p: catalog if p == fetch_games.GAMES_STEAM_JSON else tmp_path / p
    )
    monkeypatch.setattr(fetch_games, "write_catalog_text", lambda _p, text: catalog.write_text(text, encoding="utf-8"))
    monkeypatch.setattr("fetchers._base.personal_path", lambda *_a, **_k: tmp_path / "personal.json")
    with patch.object(fetch_games, "load_dotenv"), patch.object(fetch_games, "SteamClient", return_value=steam):
        with patch.object(fetch_games, "HltbClient"):
            with patch.object(
                fetch_games.sys,
                "argv",
                ["fetch_games.py", "--skip-hltb", "--only-new", "--allow-empty", "--allow-drift", *argv],
            ):
                return fetch_games.main()


def _steam_mock(owned: list[dict], summaries: dict[int, dict | Exception]) -> MagicMock:
    steam = MagicMock()
    steam.get_owned_games.return_value = owned
    steam.cached_app_details.return_value = None
    steam.get_app_details.side_effect = lambda appid, refresh=False: {
        "success": True,
        "data": {"type": "game", "name": f"Game {appid}", "genres": [], "categories": []},
    }

    def summary(appid: int, refresh: bool = False, **_: object) -> dict:
        value = summaries[appid]
        if isinstance(value, Exception):
            raise value
        return value

    steam.get_review_summary.side_effect = summary
    return steam


def test_only_new_fetches_reviews_for_new_games_and_refreshes_stale_rows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cached = [
        {"appid": 1, "id": 1, "store": "steam", "name": "Old", "type": "game", "steam_review_percent": 60.0},
        {"appid": 2, "id": 2, "store": "steam", "name": "Unscored", "type": "game", "steam_review_percent": None},
        {
            "appid": 3,
            "id": 3,
            "store": "steam",
            "name": "Fresh",
            "type": "game",
            "steam_review_percent": 90.0,
            FETCHED_AT_FIELD: datetime.now(UTC).isoformat(),
        },
    ]
    catalog = _games_catalog(tmp_path, cached)
    owned = [{"appid": n, "name": f"G{n}", "playtime_forever": 0} for n in (1, 2, 3, 4)]
    steam = _steam_mock(owned, {1: _summary(75.0), 2: _summary(82.0), 3: _summary(10.0), 4: _summary(88.0)})
    assert _run_games(monkeypatch, tmp_path, catalog, steam) == 0
    rows = {r["appid"]: r for r in json.loads(catalog.read_text(encoding="utf-8"))["games"]}
    assert rows[1]["steam_review_percent"] == 75.0
    assert rows[2]["steam_review_percent"] == 82.0
    assert rows[3]["steam_review_percent"] == 90.0  # fresh: left alone
    assert rows[4]["steam_review_percent"] == 88.0  # new game scored on first sight


def test_failed_stale_refresh_keeps_score_and_leaves_queue(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cached = [{"appid": 1, "id": 1, "store": "steam", "name": "Old", "type": "game", "steam_review_percent": 60.0}]
    catalog = _games_catalog(tmp_path, cached)
    steam = _steam_mock(
        [{"appid": 1, "name": "G1", "playtime_forever": 0}], {1: requests.ConnectionError("https://x?key=SECRET")}
    )
    assert _run_games(monkeypatch, tmp_path, catalog, steam) == 0
    row = json.loads(catalog.read_text(encoding="utf-8"))["games"][0]
    assert row["steam_review_percent"] == 60.0
    assert row[CHECKED_AT_FIELD]


def test_wishlist_only_new_refreshes_stale_and_unscored_rows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    catalog = tmp_path / "games_wishlist.json"
    rows = [
        {"store": "wishlist", "id": 10, "appid": 10, "name": "Was unreleased", "steam_review_percent": None},
        {"store": "wishlist", "id": 11, "appid": 11, "name": "Old", "steam_review_percent": 50.0},
        {
            "store": "wishlist",
            "id": 12,
            "appid": 12,
            "name": "Fresh",
            "steam_review_percent": 70.0,
            FETCHED_AT_FIELD: datetime.now(UTC).isoformat(),
        },
    ]
    catalog.write_text(json.dumps({"games": rows}), encoding="utf-8")

    steam = MagicMock()
    steam.cached_app_details.return_value = {"metacritic": {"score": 84}}
    steam.get_app_details.return_value = {"success": True, "data": {"type": "game"}}
    steam.get_review_summary.side_effect = lambda appid, **_: _summary({10: 91.0, 11: 66.0, 12: 1.0}[appid])

    monkeypatch.setattr(fetch_wishlist, "resolve_env", lambda key, **_: "x")
    monkeypatch.setattr(fetch_wishlist, "fetch_wishlist_items", lambda *_a: [{"appid": a} for a in (10, 11, 12)])
    monkeypatch.setattr(fetch_wishlist, "load_existing_games", lambda _p: {str(r["id"]): r for r in rows})
    monkeypatch.setattr(
        fetch_wishlist, "write_catalog_text", lambda _p, text: catalog.write_text(text, encoding="utf-8")
    )
    monkeypatch.setattr(fetch_wishlist, "refuse_drift_result", lambda *a, **k: None)
    with patch.object(fetch_wishlist, "load_dotenv"), patch.object(fetch_wishlist, "SteamClient", return_value=steam):
        with patch.object(fetch_wishlist, "HltbClient"):
            with patch.object(
                fetch_wishlist.sys, "argv", ["fetch_wishlist.py", "--skip-hltb", "--only-new", "--allow-empty"]
            ):
                assert fetch_wishlist.main() == 0
    out = {r["id"]: r for r in json.loads(catalog.read_text(encoding="utf-8"))["games"]}
    assert out[10]["steam_review_percent"] == 91.0
    assert out[11]["steam_review_percent"] == 66.0
    assert out[12]["steam_review_percent"] == 70.0
    assert out[10]["metacritic_score"] == 84


def test_wishlist_only_new_overlays_steam_prices_with_refresh(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    catalog = tmp_path / "games_wishlist.json"
    rows = [
        {
            "store": "wishlist",
            "id": 20,
            "appid": 20,
            "name": "Cached Sale",
            "price": "$19.99",
            "price_initial": "$19.99",
            "discount_percent": 0,
            "currency": "USD",
            "steam_review_percent": 80.0,
            FETCHED_AT_FIELD: datetime.now(UTC).isoformat(),
        },
    ]
    catalog.write_text(json.dumps({"games": rows}), encoding="utf-8")

    steam = MagicMock()
    steam.cached_app_details.return_value = None
    steam.get_app_details.return_value = {
        "success": True,
        "data": {
            "type": "game",
            "price_overview": {
                "currency": "USD",
                "final": 999,
                "initial": 1999,
                "discount_percent": 50,
            },
        },
    }
    steam.get_review_summary.side_effect = lambda appid, **_: _summary(80.0)
    batch = MagicMock(
        return_value={
            20: steam.get_app_details.return_value["data"],
        }
    )
    monkeypatch.setattr(fetch_wishlist, "fetch_steam_prices", batch)

    monkeypatch.setattr(fetch_wishlist, "resolve_env", lambda key, **_: "x")
    monkeypatch.setattr(fetch_wishlist, "fetch_wishlist_items", lambda *_a: [{"appid": 20}])
    monkeypatch.setattr(fetch_wishlist, "load_existing_games", lambda _p: {str(r["id"]): r for r in rows})
    monkeypatch.setattr(
        fetch_wishlist, "write_catalog_text", lambda _p, text: catalog.write_text(text, encoding="utf-8")
    )
    monkeypatch.setattr(fetch_wishlist, "refuse_drift_result", lambda *a, **k: None)
    with patch.object(fetch_wishlist, "load_dotenv"), patch.object(fetch_wishlist, "SteamClient", return_value=steam):
        with patch.object(fetch_wishlist, "HltbClient"):
            with patch.object(
                fetch_wishlist.sys, "argv", ["fetch_wishlist.py", "--skip-hltb", "--only-new", "--allow-empty"]
            ):
                assert fetch_wishlist.main() == 0
    batch.assert_called_once_with(steam, [20])
    steam.get_app_details.assert_not_called()
    out = json.loads(catalog.read_text(encoding="utf-8"))["games"][0]
    assert out["price"] == "$9.99"
    assert out["discount_percent"] == 50
