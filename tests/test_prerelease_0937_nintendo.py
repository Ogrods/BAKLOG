# ruff: noqa: F811
"""Nintendo wishlist pagination, legacy migration, and negative-cache regressions."""

from __future__ import annotations

import json
import sys
from unittest.mock import MagicMock

import pytest

from fetchers import fetch_nintendo_wishlist as nw
from tests.test_prerelease_0937_steam import env  # noqa: F401


def _item(n=1, **extra):
    return {
        "nsUid": f"7001000000000{n}",
        "title": f"Game {n}",
        "url": f"/us/store/products/game-{n}-switch/",
        **extra,
    }


def _payload(items, has_next=False, errors=None):
    out = {"data": {"customer": {"id": "customer", "wishList": {"items": items, "hasNextPage": has_next}}}}
    if errors:
        out["errors"] = errors
    return out


@pytest.fixture
def browser(env, monkeypatch):
    import auth.cdp_browser as cdp

    state = {"first": [_payload([_item(1)], has_next=True)], "next": None}
    page = MagicMock()
    page.url = nw.WISHLIST_URL
    page.content.return_value = "<html>" + "x" * 2100 + "</html>"
    ctx = MagicMock()
    ctx.request.get.return_value.status = 200
    ctx.request.get.return_value.text.return_value = ""
    monkeypatch.setattr(cdp, "launch_persistent_profile", lambda *a, **k: ctx)
    monkeypatch.setattr(cdp, "close_browser_bounded", lambda *a, **k: None)
    monkeypatch.setattr(nw, "profile_dir", lambda *_: env.root)
    monkeypatch.setattr(nw, "_close_stale_nintendo_tabs", lambda *_: None)
    monkeypatch.setattr(nw, "_pick_render_page", lambda *_: page)
    monkeypatch.setattr(nw, "_goto_wishlist_page", lambda p, c: p)
    monkeypatch.setattr(nw, "_load_storefront_auth_from_page", lambda *a: {})
    monkeypatch.setattr(nw, "_is_guest_storefront_auth", lambda *_: False)
    monkeypatch.setattr(nw, "_graphql_auth_ready", lambda *_: True)

    def drain(*a, **k):
        first, state["first"] = state["first"], []
        return first

    monkeypatch.setattr(nw, "_drain_nintendo_candidates", drain)
    monkeypatch.setattr(nw, "_direct_wishlist_graphql", lambda *a, **k: state["next"])
    monkeypatch.setattr(nw, "_direct_wishlist_graphql_via_page", lambda *a, **k: state["next"])
    monkeypatch.setattr(nw, "load_dotenv", lambda: None)
    monkeypatch.setattr(nw, "apply_fx_before_wishlist_write", lambda p: p)
    invalid = MagicMock()
    monkeypatch.setattr(nw, "mark_invalid", invalid)
    state["invalid"] = invalid

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["nintendo", "--allow-drift", "--allow-empty", *args])
        return nw.main()

    state["run"] = run
    return state


def _previous(env):
    rows = []
    for n in (1, 2):
        row = nw._build_row(nw._item_from_dict(_item(n)), None)
        row["hltb_main_hours"] = 12
        rows.append(row)
    return env.write("games_wishlist_nintendo.json", {"games": rows})


@pytest.mark.parametrize(
    "next_page",
    [
        None,
        {"errors": [{"message": "failed"}], "data": None},
        _payload([_item(2)], errors=[{"message": "partial"}]),
    ],
)
def test_failed_next_page_preserves_previous_wishlist(env, browser, next_page):
    path = _previous(env)
    before = path.read_bytes()
    browser["next"] = next_page
    assert browser["run"]("--only-new") == 1
    assert path.read_bytes() == before
    browser["invalid"].assert_not_called()


def test_first_page_graphql_error_preserves_previous_wishlist(env, browser):
    path = _previous(env)
    before = path.read_bytes()
    browser["first"] = [_payload([_item(1)], errors=[{"message": "partial"}])]
    assert browser["run"]() == 1
    assert path.read_bytes() == before


def test_complete_pagination_writes_all_pages(env, browser):
    browser["next"] = _payload([_item(2)])
    assert browser["run"]() == 0
    assert len(env.read("games_wishlist_nintendo.json")["games"]) == 2


@pytest.mark.parametrize("live_genres", [[], ["Adventure"]])
def test_incremental_sync_migrates_legacy_genres_and_links(env, browser, live_genres):
    row = nw._build_row(nw._item_from_dict(_item(1)), None)
    row["genres"] = ["Games", "Nintendo Switch", "Nintendo 3DS Family"]
    row["store_url"] = f"https://www.nintendo.com/us/store/products/game/{row['nintendo_product_id']}/"
    row["hltb_main_hours"] = 12
    env.write("games_wishlist_nintendo.json", {"games": [row]})
    browser["first"] = [_payload([_item(1, genres=live_genres)])]
    assert browser["run"]("--only-new") == 0
    out = env.row("games_wishlist_nintendo.json")
    assert out["genres"] == live_genres
    assert out["store_url"] == "https://www.nintendo.com/us/store/products/game-1-switch/"
    assert out["hltb_main_hours"] == 12


def test_nintendo_negative_cache_skips_repeated_catalog_requests(env, monkeypatch):
    from enrichers import enrich_nintendo_meta as mod

    row = nw._build_row(nw._item_from_dict(_item(1)), None)
    env.write("games_wishlist_nintendo.json", {"games": [row]})
    fetch = MagicMock(return_value={})
    monkeypatch.setattr(mod, "fetch_records", fetch)
    assert mod.main(["--stores", "wishlist"]) == 0
    assert fetch.call_count == 1
    assert mod.main(["--stores", "wishlist"]) == 0
    assert fetch.call_count == 1
    assert mod.main(["--stores", "wishlist", "--retry-misses"]) == 0
    assert fetch.call_count == 2
    assert json.loads(mod.mapping_file().read_text(encoding="utf-8"))["nsuid_misses"]
