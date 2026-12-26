"""Wishlist --only-new price overlay: keep cache on a live miss, drop FX snapshots on change."""

from __future__ import annotations

from fetchers._base import overlay_wishlist_prices
from fetchers.fetch_wishlist import _steam_wishlist_price_fields


def test_overlay_keeps_cached_sale_when_live_price_is_missing():
    cached = {
        "id": "1",
        "price": "$19.99",
        "price_initial": "$39.99",
        "discount_percent": 50,
        "currency": "USD",
        "price_native": "$19.99",
        "currency_native": "USD",
        "fx_converted": True,
    }
    live = {"price": None, "price_initial": None, "discount_percent": None, "currency": None}
    kept = overlay_wishlist_prices(cached, live)
    assert kept.pop("price_unverified_since")
    assert kept == cached
    assert overlay_wishlist_prices(cached, None)["price"] == "$19.99"
    sentinel = {**live, "price": "N/A"}
    assert overlay_wishlist_prices(cached, sentinel)["price"] == "$19.99"
    assert overlay_wishlist_prices(cached, {**live, "price": "-"})["discount_percent"] == 50


def test_overlay_writes_live_sale_and_clears_fx_snapshot():
    cached = {
        "id": "1",
        "price": "$19.99",
        "price_initial": "$39.99",
        "discount_percent": 50,
        "currency": "USD",
        "price_amount": 19.99,
        "price_amount_initial": 39.99,
        "price_native": "$19.99",
        "price_initial_native": "$39.99",
        "currency_native": "USD",
        "fx_converted": True,
    }
    live = {
        "price": "$9.99",
        "price_initial": "$39.99",
        "discount_percent": 75,
        "currency": "USD",
    }
    row = overlay_wishlist_prices(cached, live)
    assert row["price"] == "$9.99"
    assert row["discount_percent"] == 75
    assert "price_native" not in row
    assert "fx_converted" not in row
    assert "price_amount" not in row


def test_overlay_can_clear_discount_when_the_sale_ends():
    cached = {
        "price": "$9.99",
        "price_initial": "$39.99",
        "discount_percent": 75,
        "currency": "USD",
    }
    live = {
        "price": "$39.99",
        "price_initial": "$39.99",
        "discount_percent": 0,
        "currency": "USD",
    }
    row = overlay_wishlist_prices(cached, live)
    assert row["price"] == "$39.99"
    assert row["discount_percent"] == 0


def test_steam_price_fields_need_overview_or_free():
    assert _steam_wishlist_price_fields(None)["price"] is None
    assert _steam_wishlist_price_fields({"is_free": True})["price"] == "Free"
    fields = _steam_wishlist_price_fields(
        {
            "price_overview": {
                "currency": "USD",
                "final": 999,
                "initial": 1999,
                "discount_percent": 50,
            }
        }
    )
    assert fields["price"] == "$9.99"
    assert fields["discount_percent"] == 50


def test_steam_price_fields_keep_a_zero_final_price():
    fields = _steam_wishlist_price_fields(
        {
            "price_overview": {
                "currency": "USD",
                "final": 0,
                "initial": 1999,
                "discount_percent": 100,
            }
        }
    )
    assert fields["price"] == "$0"
    assert fields["discount_percent"] == 100
