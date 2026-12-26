"""Pre-release smoke: live Nintendo eShop catalog contracts.

Run with:
    python -m pytest -q -m release_smoke tests/test_nintendo_catalog_live.py
"""

from __future__ import annotations

import re

import pytest
import requests

from clients import nintendo_catalog as nc

# Super Mario Odyssey, US eShop.
TITLE_ID = "0100000000010000"
NSUID = "70010000001130"


def _assert_record(record: dict | None) -> None:
    assert record is not None, "Nintendo catalog did not return Super Mario Odyssey"
    assert "super mario odyssey" in str(record.get("title") or "").lower()
    fields = nc.catalog_fields(record)
    assert fields["nintendo_nsuid"] == NSUID
    assert fields["nintendo_url_key"]
    assert fields["nintendo_genres"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", fields["nintendo_release_date"] or "")
    assert fields["nintendo_publisher"]
    assert str(fields["nintendo_box_art"] or "").startswith("https://")


@pytest.mark.release_smoke
def test_nintendo_title_resolves_to_catalog_record() -> None:
    with requests.Session() as session:
        nsuid = nc.resolve_nsuid(TITLE_ID, session=session)
        assert nsuid == NSUID, "Nintendo eShop redirect no longer resolves the title id"
        sku = nc.sku_for_nsuid(NSUID)
        records = nc.fetch_records([sku], session=session)
        _assert_record(records.get(sku))


@pytest.mark.release_smoke
def test_nintendo_catalog_exact_title_search() -> None:
    with requests.Session() as session:
        record = nc.search_exact_title("Super Mario Odyssey", session=session)
    _assert_record(record)
