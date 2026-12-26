"""Steam review score freshness: client cache TTL + row-level refresh batches."""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from clients.steam_client import REVIEW_CACHE_TTL_SEC, SteamClient
from shared.review_freshness import (
    FETCHED_AT_FIELD,
    apply_review_summary,
    is_stale,
    stalest_rows,
)

NOW = datetime(2026, 12, 24, tzinfo=UTC)


def _iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


def _ok_payload(total: int = 10, positive: int = 9) -> MagicMock:
    payload = {
        "response": {
            "query_summary": {
                "total_reviews": total,
                "total_positive": positive,
                "total_negative": total - positive,
                "review_score": 8,
                "review_score_desc": "Very Positive",
            }
        }
    }
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {"content-type": "application/json"}
    resp.url = "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/"
    resp.text = json.dumps(payload)
    resp.json.return_value = payload
    resp.raise_for_status = MagicMock()
    return resp


def test_is_stale_rules() -> None:
    assert is_stale({}, now=NOW)
    assert is_stale({FETCHED_AT_FIELD: "garbage"}, now=NOW)
    assert is_stale({FETCHED_AT_FIELD: _iso(31)}, now=NOW)
    assert not is_stale({FETCHED_AT_FIELD: _iso(2)}, now=NOW)


def test_stalest_rows_orders_unstamped_first_and_skips_unscored() -> None:
    rows = [
        {"id": "fresh", "steam_appid": 1, "steam_review_percent": 90, FETCHED_AT_FIELD: _iso(1)},
        {"id": "old", "steam_appid": 2, "steam_review_percent": 80, FETCHED_AT_FIELD: _iso(90)},
        {"id": "never", "steam_appid": 3, "steam_review_percent": 70},
        {"id": "unscored", "steam_appid": 4, "steam_review_percent": None},
        {"id": "no-appid", "steam_review_percent": 75},
    ]
    picked = stalest_rows(rows, lambda r: r.get("steam_appid"), now=NOW)
    assert [r["id"] for r in picked] == ["never", "old"]
    assert [r["id"] for r in stalest_rows(rows, lambda r: r.get("steam_appid"), limit=1, now=NOW)] == ["never"]


def test_apply_review_summary_never_blanks_a_known_score() -> None:
    row = {"steam_review_percent": 88.0, FETCHED_AT_FIELD: _iso(40)}
    assert apply_review_summary(row, {"percent_positive": None, "fetched_at": _iso(0)}) is False
    assert row["steam_review_percent"] == 88.0
    assert row[FETCHED_AT_FIELD] == _iso(40)
    assert row["steam_reviews_checked_at"]
    row[FETCHED_AT_FIELD] = _iso(40)
    assert apply_review_summary(row, {"percent_positive": None}) is False
    assert row[FETCHED_AT_FIELD] == _iso(40)
    assert apply_review_summary(row, None) is False
    assert apply_review_summary(
        row, {"percent_positive": 91.5, "total_reviews": 200, "review_score_desc": "Very Positive"}
    )
    assert row["steam_review_percent"] == 91.5
    assert row["steam_review_count"] == 200


def test_client_serves_fresh_cache_without_network(tmp_path: Path) -> None:
    client = SteamClient("k", "s", cache_dir=tmp_path)
    client._write_cache(
        "reviews", "10", {"percent_positive": 77.0, "fetched_at": datetime.now(UTC).isoformat()}
    )
    with patch("clients.steam_client.requests.get") as get:
        assert client.get_review_summary(10)["percent_positive"] == 77.0
    get.assert_not_called()


def test_client_refetches_expired_cache_and_stamps_it(tmp_path: Path) -> None:
    client = SteamClient("k", "s", cache_dir=tmp_path)
    client._write_cache("reviews", "11", {"percent_positive": 50.0})
    path = tmp_path / "reviews" / "11.json"
    old = time.time() - REVIEW_CACHE_TTL_SEC - 3600
    os.utime(path, (old, old))
    with patch("clients.steam_client.requests.get", return_value=_ok_payload()) as get:
        with patch.object(SteamClient, "_throttle_store"):
            result = client.get_review_summary(11)
    assert get.call_count == 1
    assert result["percent_positive"] == 90.0
    assert json.loads(path.read_text(encoding="utf-8"))["fetched_at"]


def test_client_keeps_stale_cache_when_refetch_fails(tmp_path: Path) -> None:
    client = SteamClient("k", "s", cache_dir=tmp_path)
    client._write_cache("reviews", "12", {"percent_positive": 64.0, "fetched_at": "2020-01-01T00:00:00+00:00"})
    with patch("clients.steam_client.requests.get", side_effect=requests.ConnectionError("dns")):
        with patch.object(SteamClient, "_throttle_store"), patch("clients.steam_client.time.sleep"):
            result = client.get_review_summary(12)
    assert result["percent_positive"] == 64.0


def test_enricher_refreshes_stale_scores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import enrichers.enrich_steam_reviews as enrich

    gog_path = tmp_path / "games_gog.json"
    gog_path.write_text(
        json.dumps(
            {
                "games": [
                    {"id": "a", "name": "Old Score", "steam_appid": 100, "steam_review_percent": 60.0},
                    {
                        "id": "b",
                        "name": "Fresh Score",
                        "steam_appid": 200,
                        "steam_review_percent": 95.0,
                        FETCHED_AT_FIELD: datetime.now(UTC).isoformat(),
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    map_path = tmp_path / "steam_review_map.json"
    map_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        enrich, "catalog_file", lambda rel: gog_path if rel.name == "games_gog.json" else tmp_path / f"x-{rel.name}"
    )
    monkeypatch.setattr(enrich, "write_catalog_text", lambda rel, text: gog_path.write_text(text, encoding="utf-8"))
    monkeypatch.setattr(enrich, "mapping_file", lambda: map_path)
    monkeypatch.setattr(enrich, "load_steam_match_overrides", lambda: {})
    monkeypatch.setattr(enrich, "resolve_env", lambda *a, **k: "")
    monkeypatch.setattr(enrich, "load_dotenv", lambda: None)
    monkeypatch.setattr(sys, "argv", ["enrich_steam_reviews.py", "--stores", "gog"])

    calls: list[int] = []

    class FakeSteam:
        def get_review_summary(self, appid: int, refresh: bool = False) -> dict:
            calls.append(appid)
            return {"percent_positive": 72.0, "total_reviews": 900, "fetched_at": datetime.now(UTC).isoformat()}

    with patch.object(enrich, "SteamClient", lambda **k: FakeSteam()):
        assert enrich.main() == 0
    rows = {r["id"]: r for r in json.loads(gog_path.read_text(encoding="utf-8"))["games"]}
    assert calls == [100]
    assert rows["a"]["steam_review_percent"] == 72.0
    assert rows["a"][FETCHED_AT_FIELD]
    assert rows["b"]["steam_review_percent"] == 95.0
