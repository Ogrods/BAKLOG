"""ITAD clears confirmed absent deals and prices from a previous currency."""

import json

import pytest
import requests

import fetchers.fetch_itad as fetch_itad
from clients.itad_client import ItadClient


def _deal(gid, amount=10, currency="USD"):
    return {
        "id": gid,
        "deals": [
            {
                "shop": {"name": "Steam"},
                "price": {"amount": amount, "currency": currency},
                "regular": {"amount": 20, "currency": currency},
                "cut": 50,
            }
        ],
    }


@pytest.fixture()
def env(tmp_path, monkeypatch):
    state = {
        "response": [],
        "deferred": set(),
        "error": None,
        "path": tmp_path / "itad_prices.json",
    }
    games = [{"appid": i, "name": f"G{i}"} for i in range(1, 5)]
    (tmp_path / "games_wishlist.json").write_text(json.dumps({"games": games}), encoding="utf-8")
    prior = {
        "currency": "USD",
        "country": "US",
        "count": 4,
        "by_key": {
            f"wishlist:{i}": {
                "price": 5 + i,
                "currency": "USD",
                "cut": 50,
                "match": "appid",
                "title": f"G{i}",
            }
            for i in range(1, 5)
        },
    }
    state["path"].write_text(json.dumps(prior), encoding="utf-8")

    client = ItadClient("test-key", cache_dir=tmp_path / "cache")

    def post(path, body, params=None):
        if state["error"]:
            raise state["error"]
        return state["response"]

    monkeypatch.setattr(client, "_post", post)
    monkeypatch.setattr(client, "is_lookup_cached", lambda title, appid=None: title not in state["deferred"])
    monkeypatch.setattr(client, "lookup_title", lambda title, appid=None: f"id-{appid}")
    monkeypatch.setattr(fetch_itad, "ItadClient", lambda *a, **k: client)
    monkeypatch.setattr(fetch_itad, "catalog_path", lambda name: tmp_path / str(name))
    monkeypatch.setattr(fetch_itad, "itad_path", lambda: state["path"])
    monkeypatch.setattr(fetch_itad, "resolve_env", lambda *a, **k: "test-key")
    monkeypatch.setattr(fetch_itad, "ensure_fx_rates", lambda **k: None)
    monkeypatch.setattr(fetch_itad, "load_dotenv", lambda: None)
    monkeypatch.setattr(fetch_itad, "refresh_wishlist_fx_after_itad", lambda *a, **k: (0, 0))

    def run(*args):
        monkeypatch.setattr("sys.argv", ["fetch_itad", *args])
        code = fetch_itad.main()
        return code, json.loads(state["path"].read_text(encoding="utf-8"))

    state["run"] = run
    state["prior"] = prior
    return state


def test_confirmed_no_deal_clears_only_that_game(env):
    env["deferred"] = {"G4"}
    fetch_budget = fetch_itad.ITAD_LOOKUP_BUDGET
    try:
        fetch_itad.ITAD_LOOKUP_BUDGET = 0
        env["response"] = [
            _deal("id-1"),
            {"id": "id-2", "deals": []},
            # id-3 is omitted from the response: no confirmation.
        ]
        code, doc = env["run"]("--country", "US")
    finally:
        fetch_itad.ITAD_LOOKUP_BUDGET = fetch_budget
    assert code == 0
    assert set(doc["by_key"]) == {"wishlist:1", "wishlist:3", "wishlist:4"}
    assert doc["by_key"]["wishlist:1"]["price"] == 10
    assert doc["by_key"]["wishlist:3"] == env["prior"]["by_key"]["wishlist:3"]
    assert doc["by_key"]["wishlist:4"] == env["prior"]["by_key"]["wishlist:4"]


def test_all_confirmed_expired_deals_are_cleared(env):
    env["response"] = [{"id": f"id-{i}", "deals": []} for i in range(1, 5)]
    code, doc = env["run"]("--country", "US")
    assert code == 0
    assert doc["by_key"] == {}
    assert doc["count"] == 0


def test_currency_change_discards_retained_old_currency(env):
    env["deferred"] = {"G4"}
    old = fetch_itad.ITAD_LOOKUP_BUDGET
    fetch_itad.ITAD_LOOKUP_BUDGET = 0
    try:
        env["response"] = [_deal("id-1", 8, "GBP")]
        code, doc = env["run"]("--country", "GB")
    finally:
        fetch_itad.ITAD_LOOKUP_BUDGET = old
    assert code == 0
    assert doc["currency"] == "GBP"
    assert set(doc["by_key"]) == {"wishlist:1"}
    assert doc["by_key"]["wishlist:1"]["currency"] == "GBP"


@pytest.mark.parametrize("response", [{}, [], [{"id": "id-2", "deals": None}]])
def test_unconfirmed_response_retains_previous_prices(env, response):
    env["response"] = response
    code, doc = env["run"]("--country", "US")
    assert code == 2
    assert doc == env["prior"]


def test_failed_request_retains_previous_prices(env):
    env["error"] = requests.HTTPError("500")
    code, doc = env["run"]("--country", "US")
    assert code == 1
    assert doc == env["prior"]
