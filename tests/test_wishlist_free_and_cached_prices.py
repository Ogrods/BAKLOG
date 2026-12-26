"""Free store prices and preservation of cached prices during full refreshes."""

import json
import sys
from unittest.mock import MagicMock

import pytest

from clients.psn_client import PsnWishlistEntry, _parse_wishlist_price
from fetchers import fetch_gog_wishlist as gog
from fetchers import fetch_psn_wishlist as psn
from fetchers import fetch_xbox_wishlist as xbox


@pytest.mark.parametrize(
    "price",
    [
        {"listPrice": 0, "msrp": 59.99, "currencyCode": "USD"},
        {"ListPrice": 0.0, "MSRP": 59.99, "CurrencyCode": "USD"},
    ],
)
def test_xbox_free_sale_is_zero_and_full_discount(price):
    assert xbox._pick_price({"specificPrices": price}) == ("Free", "$59.99", 100, "USD")


def test_xbox_free_to_play_has_no_discount():
    assert xbox._pick_price({"price": {"listPrice": 0, "msrp": 0, "currencyCode": "USD"}}) == (
        "Free",
        "Free",
        None,
        "USD",
    )


@pytest.mark.parametrize(
    "price",
    [
        {"basePrice": "$59.99", "discountedPrice": "$0.00"},
        {"basePrice": "$59.99", "discountedPrice": "Free"},
        {"basePrice": "$59.99", "discountedPrice": None, "isFree": True},
        {"basePrice": "$59.99", "discountedPrice": 0},
    ],
)
def test_psn_free_sale_is_full_discount(price):
    current, initial, discount = _parse_wishlist_price(price)
    assert current in ("$0.00", "Free")
    assert initial == "$59.99"
    assert discount == 100


def test_psn_regular_and_free_to_play_prices():
    assert _parse_wishlist_price({"basePrice": "$20.00", "discountedPrice": "$10.00"}) == (
        "$10.00",
        "$20.00",
        50,
    )
    assert _parse_wishlist_price({"basePrice": "$0.00", "isFree": True})[2] is None
    assert _parse_wishlist_price({"basePrice": "$20.00"}) == ("$20.00", "$20.00", None)


CACHED = {
    "price": "$9",
    "price_initial": "$18",
    "discount_percent": 50,
    "currency": "EUR",
    "price_native": "$10",
    "price_initial_native": "$20",
    "currency_native": "USD",
    "price_amount": 9,
    "price_amount_initial": 18,
    "fx_converted": True,
}


def _common(monkeypatch, module, name):
    written = []
    monkeypatch.setattr(sys, "argv", [name, "--refresh"])
    monkeypatch.setattr(module, "load_dotenv", lambda: None)
    monkeypatch.setattr(module, "run_with_heartbeat", lambda fn, *a, **k: fn())
    monkeypatch.setattr(module, "refuse_empty_result", lambda *a, **k: None)
    monkeypatch.setattr(module, "refuse_drift_result", lambda *a, **k: None)
    monkeypatch.setattr(module, "carry_enrichment_from_catalog", lambda rows, path: rows)
    monkeypatch.setattr(module, "apply_fx_before_wishlist_write", lambda p: p)
    monkeypatch.setattr(module, "write_catalog_text", lambda p, text: written.append(json.loads(text)))
    monkeypatch.setattr(module.time, "sleep", lambda *_: None)
    return written


def test_gog_full_refresh_preserves_failed_individual_price(monkeypatch):
    written = _common(monkeypatch, gog, "gog")
    monkeypatch.setattr(gog, "resolve_env", lambda *a, **k: "x")
    monkeypatch.setattr(gog, "probe_gog_session", lambda *_: None)
    monkeypatch.setattr(gog, "GogClient", MagicMock())
    monkeypatch.setattr(gog, "_fetch_wishlist_ids", lambda *a, **k: [1, 2, 3])
    monkeypatch.setattr(gog, "_fetch_product", lambda s, i, c: {"title": f"Game {i}"})

    def price(session, i, country):
        if i in (1, 3):
            return None
        return {
            "_embedded": {
                "prices": [{"finalPrice": "0 USD", "basePrice": "2000 USD", "currency": {"code": "USD"}}]
            }
        }

    monkeypatch.setattr(gog, "_fetch_price", price)
    monkeypatch.setattr(
        gog,
        "load_existing_games",
        lambda _: {
            "1": {"id": 1, "name": "Game 1", **CACHED},
            "2": {"id": 2, "name": "Game 2", **CACHED},
        },
    )
    assert gog.main() == 0
    rows = {r["id"]: r for r in written[-1]["games"]}
    for key, value in CACHED.items():
        assert rows[1][key] == value
    assert rows[2]["price"] == "Free"
    assert rows[2]["discount_percent"] == 100
    assert rows[3]["price"] is None


@pytest.mark.parametrize("store", ["xbox", "psn"])
def test_console_full_refresh_preserves_missing_prices(monkeypatch, store):
    if store == "xbox":
        module = xbox
        written = _common(monkeypatch, module, store)
        ids = ["9N16JD2DGTLB", "9N16JD2DGTLC"]
        monkeypatch.setattr(module, "capture_xbox_wishlist_preloaded_state", lambda **k: {})
        monkeypatch.setattr(module, "validate_xbox_wishlist_state", lambda *a, **k: None)
        monkeypatch.setattr(module, "_extract_wishlist_ids", lambda s: ([(i, None) for i in ids], {}))
        monkeypatch.setattr(
            module,
            "_index_products",
            lambda s: {
                ids[0]: {"title": "Missing price"},
                ids[1]: {
                    "title": "Free sale",
                    "price": {"listPrice": 0, "msrp": 20, "currencyCode": "USD"},
                },
            },
        )
    else:
        module = psn
        written = _common(monkeypatch, module, store)
        ids = ["1", "2"]
        monkeypatch.setattr(module, "resolve_env", lambda *a, **k: "x")
        client = MagicMock()
        client.validate_session.return_value = "tester"
        entries = []
        for i, price in zip(ids, [None, {"basePrice": "$20.00", "discountedPrice": "$0.00"}]):
            current, initial, discount = _parse_wishlist_price(price)
            entries.append(
                PsnWishlistEntry(
                    id=i,
                    name=f"Game {i}",
                    image_url=None,
                    platforms=[],
                    store_classification=None,
                    localized_classification=None,
                    kind="Product",
                    price=current,
                    price_initial=initial,
                    discount_percent=discount,
                    store_url=None,
                )
            )
        client.collect_wishlist.return_value = entries
        monkeypatch.setattr(module, "PsnClient", lambda *_: client)
    keys = [f"{store}-{i}" for i in ids]
    monkeypatch.setattr(
        module,
        "_load_existing",
        lambda: {k: {"id": k, "name": k, **CACHED} for k in keys},
    )
    assert module.main() == 0
    rows = {r["id"]: r for r in written[-1]["games"]}
    for key, value in CACHED.items():
        assert rows[keys[0]][key] == value
    assert rows[keys[1]]["discount_percent"] == 100
    assert not rows[keys[1]].get("fx_converted")
