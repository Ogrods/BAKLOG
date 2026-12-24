"""Tests for fetch_nintendo CLI error handling."""
from __future__ import annotations

import sys
from unittest.mock import patch

from clients.nintendo_client import NintendoCaptureError


def test_capture_error_does_not_mark_invalid(tmp_path, monkeypatch) -> None:
    prof = tmp_path / "profiles" / "nintendo"
    prof.mkdir(parents=True)
    (prof / "Default").mkdir()

    monkeypatch.setattr("fetchers.fetch_nintendo.profile_dir", lambda _p: prof)
    monkeypatch.setattr("fetchers.fetch_nintendo._nintendo_connected", lambda: True)
    monkeypatch.setattr("fetchers.fetch_nintendo.resolve_env", lambda *_a, **_k: "c=1")

    mark_calls: list = []

    def fake_mark_invalid(provider: str, *, error: str = "") -> None:
        mark_calls.append((provider, error))

    monkeypatch.setattr("fetchers.fetch_nintendo.mark_invalid", fake_mark_invalid)

    with patch("fetchers.fetch_nintendo.NintendoClient") as mock_cls:
        mock_cls.return_value.fetch_all_transactions.side_effect = NintendoCaptureError(
            "capture failed"
        )
        import fetchers.fetch_nintendo as fetch_nintendo

        monkeypatch.setattr(sys, "argv", ["fetch_nintendo", "--skip-hltb"])
        code = fetch_nintendo.main()

    assert code == 1
    assert mark_calls == []


def test_merge_transactions_tags_voucher_as_noise() -> None:
    from fetchers.fetch_nintendo import _merge_transactions

    rows = _merge_transactions([
        {
            "title": "Nintendo eShop Card $20",
            "content_type": "voucher",
            "transaction_type": "purchase",
            "transaction_id": "v1",
            "date": "2024-01-01",
        },
    ])
    assert len(rows) == 1
    assert "noise" in rows[0]["tags"]


def test_purchase_date_is_not_release_date_and_catalog_survives_refetch() -> None:
    from clients.nintendo_catalog import project_nintendo_catalog
    from fetchers._authoritative import NINTENDO
    from fetchers._base import merge_cached_row
    from fetchers.fetch_nintendo import _build_row

    item = {
        "id": "0100a0400dde0000",
        "application_id": "0100a0400dde0000",
        "name": "AER Memories of Old",
        "purchase_date": "2024-12-18",
        "icon_url": "https://atum.test/aer_256",
        "tags": [],
    }
    fresh = _build_row(item, None)
    assert fresh["release_date"] is None
    assert fresh["nintendo_purchase_date"] == "2024-12-18"

    cached = {
        **fresh,
        "nintendo_nsuid": "70010000019050",
        "nintendo_url_key": "aer-memories-of-old-switch",
        "nintendo_genres": ["Adventure"],
        "nintendo_release_date": "2019-08-28",
        "nintendo_box_art": "https://assets.nintendo.com/image/upload/aer",
        "genres": ["Adventure"],
        "release_date": "2019-08-28",
        "header_image": "https://assets.nintendo.com/image/upload/aer",
    }
    row = project_nintendo_catalog(merge_cached_row(fresh, cached, authoritative=NINTENDO))
    assert row["release_date"] == "2019-08-28"
    assert row["genres"] == ["Adventure"]
    assert row["header_image"] == "https://assets.nintendo.com/image/upload/aer"
    assert row["store_url"] == "https://www.nintendo.com/us/store/products/aer-memories-of-old-switch/"
    assert row["nintendo_purchase_date"] == "2024-12-18"
