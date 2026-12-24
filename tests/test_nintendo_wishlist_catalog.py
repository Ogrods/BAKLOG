"""Nintendo wishlist: genre parsing, store links, catalog enrichment carry-over."""

from __future__ import annotations

from clients.nintendo_catalog import carry_catalog_fields
from fetchers.fetch_nintendo_wishlist import WishlistItem, _build_row, _item_from_dict, _store_url


def test_storefront_categories_are_not_genres() -> None:
    item = _item_from_dict(
        {
            "nsUid": "70010000084604",
            "title": "Donkey Kong Country Returns HD",
            "categories": ["Games", "Nintendo Switch", "Nintendo 3DS Family"],
        }
    )
    assert item is not None
    assert item.genres == []


def test_store_url_fallback_uses_nsuid_redirect() -> None:
    assert _store_url("70010000084604", None) == (
        "https://www.nintendo.com/pos-redirect/70010000084604?c=US&l=en"
    )
    assert _store_url("70010000084604", "/us/store/products/dkc-switch/") == (
        "https://www.nintendo.com/us/store/products/dkc-switch/"
    )


def test_rebuilt_row_keeps_catalog_enrichment() -> None:
    item = WishlistItem(
        product_id="70010000084613",
        title="Mario & Luigi: Brothership",
        image_url=None,
        store_url="https://www.nintendo.com/pos-redirect/70010000084613?c=US&l=en",
        release_date=None,
        genres=[],
        price="$59.99",
        price_initial=None,
        discount_percent=None,
        currency="USD",
    )
    cached = {
        "id": "nintendo-70010000084613",
        "nintendo_nsuid": "70010000084613",
        "nintendo_url_key": "mario-and-luigi-brothership-switch",
        "nintendo_genres": ["Action", "RPG"],
        "nintendo_release_date": "2024-11-07",
        "nintendo_publisher": "Nintendo",
        "nintendo_box_art": "https://assets.nintendo.com/image/upload/x/hero",
        "nintendo_box_art_square": "https://assets.nintendo.com/sq.jpg",
    }
    row = carry_catalog_fields(_build_row(item, None), cached)
    assert row["genres"] == ["Action", "RPG"]
    assert row["release_date"] == "2024-11-07"
    assert row["publishers"] == ["Nintendo"]
    assert row["header_image"] == "https://assets.nintendo.com/image/upload/x/hero"
    assert row["library_image"] == "https://assets.nintendo.com/sq.jpg"
    assert row["store_url"] == (
        "https://www.nintendo.com/us/store/products/mario-and-luigi-brothership-switch/"
    )
    assert row["price"] == "$59.99"


def test_rebuilt_row_without_cache_is_unchanged() -> None:
    item = WishlistItem(
        product_id="70010000084613",
        title="Mario & Luigi: Brothership",
        image_url="https://img.test/a.jpg",
        store_url="https://www.nintendo.com/pos-redirect/70010000084613?c=US&l=en",
        release_date="2024-11-07",
        genres=["Adventure"],
        price=None,
        price_initial=None,
        discount_percent=None,
        currency=None,
    )
    row = carry_catalog_fields(_build_row(item, None), None)
    assert row["genres"] == ["Adventure"]
    assert row["header_image"] == "https://img.test/a.jpg"
    assert "nintendo_nsuid" not in row
