"""Incremental Steam wishlist refreshes batch prices and preserve failed lookups."""

import json
import sys
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
import requests

import fetchers.fetch_wishlist as fw


def _price(final=999, initial=1999, discount=50):
    return {
        "success": True,
        "data": {
            "price_overview": {
                "currency": "USD",
                "final": final,
                "initial": initial,
                "discount_percent": discount,
            }
        },
    }


@pytest.fixture()
def env(tmp_path, monkeypatch):
    catalog = tmp_path / "games_wishlist.json"
    state = {"rows": [], "calls": [], "fail_batches": set()}
    steam = MagicMock()
    steam.cached_app_details.return_value = None
    steam.get_review_summary.return_value = None
    steam.get_app_details.side_effect = lambda appid, refresh=False: {
        "success": True,
        "data": {"type": "game", "name": f"Game {appid}"},
    }

    def setup(n):
        state["rows"] = [
            {
                "store": "wishlist",
                "id": i,
                "appid": i,
                "name": f"Game {i}",
                "price": "$19.99",
                "price_initial": "$19.99",
                "discount_percent": 0,
                "currency": "USD",
                "steam_review_percent": 80,
                "steam_reviews_fetched_at": datetime.now(UTC).isoformat(),
            }
            for i in range(1, n + 1)
        ]

    def get(url, params=None, **kwargs):
        assert url == "https://store.steampowered.com/api/appdetails"
        assert params["filters"] == "price_overview"
        ids = [int(x) for x in str(params["appids"]).split(",")]
        state["calls"].append(ids)
        if len(state["calls"]) in state["fail_batches"]:
            raise requests.ConnectionError("offline")
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {str(i): _price() for i in ids}
        return resp

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["fetch_wishlist", "--skip-hltb", *args])
        assert fw.main() == 0
        return {
            r["id"]: r
            for r in json.loads(catalog.read_text(encoding="utf-8"))["games"]
        }

    monkeypatch.setattr(fw, "resolve_env", lambda key, **_: "x")
    monkeypatch.setattr(fw, "load_dotenv", lambda: None)
    monkeypatch.setattr(
        fw, "fetch_wishlist_items", lambda *_: [{"appid": r["id"]} for r in state["rows"]]
    )
    monkeypatch.setattr(
        fw, "load_existing_games", lambda _: {str(r["id"]): dict(r) for r in state["rows"]}
    )
    monkeypatch.setattr(fw, "write_catalog_text", lambda _, text: catalog.write_text(text, encoding="utf-8"))
    monkeypatch.setattr(fw, "refuse_drift_result", lambda *a, **k: None)
    monkeypatch.setattr(fw, "refuse_empty_result", lambda *a, **k: None)
    monkeypatch.setattr(fw, "apply_fx_before_wishlist_write", lambda p: p)
    monkeypatch.setattr(fw, "SteamClient", lambda *a, **k: steam)
    monkeypatch.setattr(fw, "HltbClient", MagicMock)
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(fw.time, "sleep", lambda *_: None)
    state.update(setup=setup, run=run, steam=steam)
    return state


def test_large_incremental_refresh_batches_price_requests(env):
    env["setup"](205)
    out = env["run"]("--only-new")
    assert len(out) == 205
    assert all(r["price"] == "$9.99" for r in out.values())
    assert 1 <= len(env["calls"]) <= 5
    assert sorted(i for call in env["calls"] for i in call) == list(range(1, 206))
    env["steam"].get_app_details.assert_not_called()


def test_failed_price_batch_keeps_cached_prices_and_continues(env):
    env["setup"](120)
    env["fail_batches"] = {1, 2}
    out = env["run"]("--only-new")
    assert len(env["calls"]) >= 2
    failed = set(env["calls"][0])
    for i, row in out.items():
        assert row["price"] == ("$19.99" if i in failed else "$9.99")


@pytest.mark.parametrize("args", [("--refresh",), ()])
def test_full_refresh_preserves_cached_price_when_price_missing(env, args):
    env["setup"](2)
    env["steam"].get_app_details.side_effect = lambda appid, refresh=False: {
        "success": True,
        "data": {
            "type": "game",
            "name": f"Game {appid}",
            **(
                {"price_overview": {"currency": "USD", "final": 0, "initial": 1999, "discount_percent": 100}}
                if appid == 2
                else {}
            ),
        },
    }
    out = env["run"](*args)
    assert out[1]["price"] == "$19.99"
    assert out[1]["currency"] == "USD"
    assert out[2]["price"] == "$0"
    assert out[2]["discount_percent"] == 100
