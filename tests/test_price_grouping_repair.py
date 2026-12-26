"""Grouped and decimal-comma prices in conversion, stored rows, and alerts."""

import json

import pytest

from shared import deal_alerts as da
from shared import profile_paths, wishlist_fx
from shared.fx import parse_price_amount

RATES = {"base": "USD", "rates": {"USD": 1.0, "JPY": 100.0, "EUR": 0.5}}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("¥9,000", 9000),
        ("$1,234.56", 1234.56),
        ("$1,234,567", 1234567),
        ("€9,99", 9.99),
        ("19,5 €", 19.5),
        ("1.234,56 €", 1234.56),
        ("1.234.567 €", 1234567),
        ("9\u00a0000 kr", 9000),
        ("9\u202f000,50 kr", 9000.5),
        ("CHF 1'234.50", 1234.5),
        ("₹1,23,456", 123456),
        ("-1,200.00", -1200),
        ("-5", -5),
        ("$9.99", 9.99),
        ("£45.99", 45.99),
        ("$0", 0),
        ("0,000", 0),
        ("Free", None),
        (12.5, 12.5),
        (None, None),
    ],
)
def test_parse_grouped_and_decimal_prices(value, expected):
    assert parse_price_amount(value) == expected


def test_currency_disambiguates_european_thousands():
    assert parse_price_amount("9.000 €", currency="EUR") == 9000
    assert parse_price_amount("9.000", currency="USD") == 9


def test_native_alert_uses_grouped_amount():
    state = da.empty_state()

    def scan(price):
        return da.scan_native_console_prices(
            state,
            {
                "wishlistPsn": {
                    "games": [
                        {
                            "id": "psn-1",
                            "name": "Game",
                            "price": price,
                            "currency": "JPY",
                            "discount_percent": 20,
                        }
                    ]
                }
            },
        )

    scan("¥9,000")
    [event] = scan("¥6,000")
    assert event["was"] == 9000
    assert event["price"] == 6000


@pytest.fixture()
def stored(tmp_path, monkeypatch):
    prof = tmp_path / "profiles"
    (prof / "alpha").mkdir(parents=True)
    monkeypatch.setattr(profile_paths, "ROOT", tmp_path)
    monkeypatch.setattr(profile_paths, "PROFILES_DIR", prof)
    monkeypatch.setattr(profile_paths, "INDEX_FILE", prof / "index.json")
    profile_paths.INDEX_FILE.write_text(json.dumps({"active": "alpha"}), encoding="utf-8")
    path = profile_paths.catalog_path("games_wishlist_psn.json", profile_id="alpha")
    row = {
        "id": "psn-1",
        "name": "Game",
        "currency": "USD",
        "price": "$0.09",
        "price_initial": "$0.12",
        "price_amount": 0.09,
        "price_amount_initial": 0.12,
        "currency_native": "JPY",
        "price_native": "¥9,000",
        "price_initial_native": "¥12,000",
        "fx_converted": True,
    }
    path.write_text(
        json.dumps({"fetched_at": "2026-01-01T00:00:00+00:00", "games": [row]}),
        encoding="utf-8",
    )
    fx = profile_paths.fx_rates_path(profile_id="alpha")
    fx.parent.mkdir(parents=True, exist_ok=True)
    fx.write_text(json.dumps(RATES), encoding="utf-8")
    return path


def test_reapplying_fx_repairs_previously_converted_row(stored):
    assert wishlist_fx.apply_fx_to_wishlist_file(
        "games_wishlist_psn.json", "USD", RATES, profile_id="alpha"
    ) == 1
    row = json.loads(stored.read_text(encoding="utf-8"))["games"][0]
    assert row["price_amount"] == 90
    assert row["price_amount_initial"] == 120
    assert row["price_native"] == "¥9,000"


def test_serving_wishlist_repairs_stored_row_once(stored):
    import server

    assert server._maybe_serve_empty_library_json(None, "/games_wishlist_psn.json") is False
    doc = json.loads(stored.read_text(encoding="utf-8"))
    assert doc["games"][0]["price_amount"] == 90
    assert doc["games"][0]["price_amount_initial"] == 120
    assert doc["fetched_at"] == "2026-01-01T00:00:00+00:00"
    before = stored.read_bytes()
    server._maybe_serve_empty_library_json(None, "/games_wishlist_psn.json")
    assert stored.read_bytes() == before
