"""Offline tests for clients/nintendo_catalog.py."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from clients import nintendo_catalog as nc

# Trimmed from a live store_game_en_us record (Mario & Luigi: Brothership).
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "nintendo_catalog_record.json"
BROTHERSHIP_RECORD: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))


class _Resp:
    def __init__(self, status: int, payload: Any = None, headers: dict | None = None) -> None:
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}
        self.text = json.dumps(payload) if payload is not None else ""

    def json(self) -> Any:
        return self._payload


class _Session:
    def __init__(self, *, get=None, post=None) -> None:
        self._get = get
        self._post = post
        self.posts: list[dict] = []

    def get(self, url, **kwargs):
        return self._get(url, **kwargs)

    def post(self, url, **kwargs):
        self.posts.append({"url": url, "body": json.loads(kwargs.get("data") or "{}")})
        return self._post(url, **kwargs)


def test_sku_for_nsuid() -> None:
    assert nc.sku_for_nsuid("70010000084613") == "7100084613"
    assert nc.sku_for_nsuid("70010000019050") == "7100019050"
    assert nc.sku_for_nsuid("70070000017904") == "7700017904"
    assert nc.sku_for_nsuid("70050000053587") == "7500053587"


def test_resolve_nsuid_from_redirect() -> None:
    session = _Session(
        get=lambda url, **_: _Resp(
            307, headers={"Location": "https://www.nintendo.com/pos-redirect/70010000019050?l=en&c=US"}
        )
    )
    assert nc.resolve_nsuid("0100A0400DDE0000", session=session) == "70010000019050"


def test_resolve_nsuid_not_listed_and_transient() -> None:
    assert nc.resolve_nsuid("0100", session=_Session(get=lambda url, **_: _Resp(404))) is False
    assert nc.resolve_nsuid("0100", session=_Session(get=lambda url, **_: _Resp(503))) is None


def test_fetch_records_batches_by_object_id() -> None:
    def post(url, **kwargs):
        body = json.loads(kwargs["data"])
        results = [
            BROTHERSHIP_RECORD if r["objectID"] == "7100084613" else None
            for r in body["requests"]
        ]
        return _Resp(200, {"results": results})

    session = _Session(post=post)
    skus = [f"71{i:08d}" for i in range(150)] + ["7100084613"]
    records = nc.fetch_records(skus, session=session, delay=0)
    assert list(records) == ["7100084613"]
    assert len(session.posts) == 2
    assert all(p["url"].endswith("/1/indexes/*/objects") for p in session.posts)
    assert session.posts[0]["body"]["requests"][0]["indexName"] == "store_game_en_us"


def test_fetch_records_raises_key_error_on_403() -> None:
    session = _Session(post=lambda url, **_: _Resp(403, {"message": "Index not allowed"}))
    with pytest.raises(nc.NintendoCatalogKeyError):
        nc.fetch_records(["7100084613"], session=session)


def test_search_exact_title_rejects_near_misses() -> None:
    hits = [
        {"title": "Luigi's Mansion\u2122 2 HD", "nsuid": "70010000072954", "topLevelCategoryCode": "GAMES"},
        BROTHERSHIP_RECORD,
    ]
    session = _Session(post=lambda url, **_: _Resp(200, {"hits": hits}))
    hit = nc.search_exact_title("Mario & Luigi: Brothership", session=session)
    assert hit is not None and hit["nsuid"] == "70010000084613"
    assert nc.search_exact_title("Mario & Luigi", session=session) is None


def test_catalog_fields_projection() -> None:
    fields = nc.catalog_fields(BROTHERSHIP_RECORD, now_iso="2026-12-24T00:00:00+00:00")
    assert fields["nintendo_nsuid"] == "70010000084613"
    assert fields["nintendo_genres"] == ["Action", "RPG"]
    assert fields["nintendo_release_date"] == "2024-11-07"
    assert fields["nintendo_publisher"] == "Nintendo"
    assert fields["nintendo_developer"] is None
    assert fields["nintendo_esrb"] == "Everyone"
    assert fields["nintendo_player_count"] == "Single player"
    assert fields["nintendo_box_art"].startswith("https://assets.nintendo.com/image/upload/")
    assert fields["nintendo_box_art"].endswith("store/software/switch/70010000084613/9afc95d7")


def test_map_genres_drops_other_and_dedupes() -> None:
    assert nc.map_genres(["Role playing", "RPG", "Other", "Puzzle"]) == ["RPG", "Puzzle"]


def test_project_overrides_steam_values_on_nintendo_rows() -> None:
    row = {
        "store": "nintendo",
        "genres": ["Indie"],
        "release_date": "Feb 24, 2017",
        "header_image": "https://atum.test/icon_512",
        "library_image": "https://atum.test/icon_256",
        "store_url": "https://ec.nintendo.com/apps/0100/US",
        **nc.catalog_fields(BROTHERSHIP_RECORD),
    }
    nc.project_nintendo_catalog(row)
    assert row["genres"] == ["Action", "RPG"]
    assert row["release_date"] == "2024-11-07"
    assert row["publishers"] == ["Nintendo"]
    assert row["header_image"] == row["nintendo_box_art"]
    assert row["library_image"] == "https://atum.test/icon_256"
    assert row["store_url"] == (
        "https://www.nintendo.com/us/store/products/mario-and-luigi-brothership-switch/"
    )
    snapshot = dict(row)
    nc.project_nintendo_catalog(row)
    assert row == snapshot


def test_project_is_noop_without_catalog_match() -> None:
    row = {"genres": ["Indie"], "store_url": "x"}
    assert nc.project_nintendo_catalog(dict(row)) == row


def test_nintendo_link_order() -> None:
    assert nc.nintendo_link(url_key="abc-switch", nsuid="70010000084613") == (
        "https://www.nintendo.com/us/store/products/abc-switch/"
    )
    assert nc.nintendo_link(nsuid="70010000084613", title_id="0100a0400dde0000") == (
        "https://www.nintendo.com/pos-redirect/70010000084613?c=US&l=en"
    )
    assert nc.nintendo_link(title_id="0100A0400DDE0000") == (
        "https://ec.nintendo.com/apps/0100a0400dde0000/US"
    )
    assert nc.nintendo_link(title_id="tx-123", name="Ego Protocol") == (
        "https://www.nintendo.com/us/search/#q=Ego%20Protocol"
    )
