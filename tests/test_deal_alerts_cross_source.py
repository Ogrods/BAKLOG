"""Cross-source deal alert deduplication and validation at delivery."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from shared import deal_alerts as da
from shared import profile_paths

NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)


@pytest.fixture()
def root(tmp_path, monkeypatch):
    prof = tmp_path / "profiles"
    (prof / "alpha").mkdir(parents=True)
    monkeypatch.setattr(profile_paths, "ROOT", tmp_path)
    monkeypatch.setattr(profile_paths, "PROFILES_DIR", prof)
    monkeypatch.setattr(profile_paths, "INDEX_FILE", prof / "index.json")
    profile_paths.INDEX_FILE.write_text(json.dumps({"active": "alpha"}), encoding="utf-8")
    monkeypatch.setattr(da, "_now", lambda: NOW)
    return prof / "alpha"


def write(root, name, doc):
    (root / name).write_text(json.dumps(doc), encoding="utf-8")


def native(root, price, *, name="Console Game", discount=50, present=True):
    games = []
    if present:
        games.append(
            {
                "id": "psn-1",
                "name": name,
                "price": f"${price}",
                "price_initial": "$60",
                "currency": "USD",
                "discount_percent": discount,
            }
        )
    write(root, "games_wishlist_psn.json", {"games": games})


def itad(root, price, *, key="wishlist:psn-1", title="Console Game", cut=50, present=True):
    rows = {}
    if present:
        rows[key] = {
            "price": price,
            "currency": "USD",
            "cut": cut,
            "match": "appid",
            "title": title,
            "shop": "PlayStation",
        }
    write(root, "itad_prices.json", {"currency": "USD", "by_key": rows})


def scan(minutes=0):
    return da.scan("alpha", pro=True, enabled=True, now=NOW + timedelta(minutes=minutes))


@pytest.mark.parametrize("first", ["same", "itad", "native"])
def test_same_game_alerts_once_across_sources(root, first):
    native(root, 60, discount=0)
    itad(root, 60, cut=0)
    scan()
    if first == "same":
        native(root, 30)
        itad(root, 30)
        scan(1)
    elif first == "itad":
        itad(root, 30)
        scan(1)
        pending = da.take_pending(profile_id="alpha")
        da.ack([e["id"] for e in pending], profile_id="alpha")
        native(root, 30)
        assert scan(2) == 0
        assert da.take_pending(profile_id="alpha") == []
        return
    else:
        native(root, 30)
        scan(1)
        pending = da.take_pending(profile_id="alpha")
        da.ack([e["id"] for e in pending], profile_id="alpha")
        itad(root, 30)
        assert scan(2) == 0
        assert da.take_pending(profile_id="alpha") == []
        return
    assert len(da.take_pending(profile_id="alpha")) == 1


def test_same_title_on_different_stores_deduplicates(root):
    write(root, "games_wishlist.json", {"games": [{"id": 10, "appid": 10, "name": "Shared Game"}]})
    native(root, 60, name="Shared Game", discount=0)
    itad(root, 60, key="wishlist:10", title="Shared Game", cut=0)
    scan()
    native(root, 30, name="Shared Game")
    itad(root, 30, key="wishlist:10", title="Shared Game")
    scan(1)
    assert len(da.take_pending(profile_id="alpha")) == 1


def test_distinct_games_and_further_drops_still_alert(root):
    native(root, 60, discount=0)
    itad(root, 60, key="wishlist:10", title="Other Game", cut=0)
    write(root, "games_wishlist.json", {"games": [{"id": 10, "name": "Other Game"}]})
    scan()
    native(root, 30)
    itad(root, 30, key="wishlist:10", title="Other Game")
    assert scan(1) == 2
    native(root, 20)
    assert scan(2) == 1


@pytest.mark.parametrize("source", ["itad", "native"])
@pytest.mark.parametrize("change", ["ended", "removed", "deleted_deal", "lower"])
def test_delivery_rechecks_current_deal_and_wishlist(root, source, change):
    if source == "itad":
        native(root, 60, discount=0)
        itad(root, 60, cut=0)
    else:
        native(root, 60, discount=0)
    scan()
    if source == "itad":
        itad(root, 30)
    else:
        native(root, 30)
    assert scan(1) == 1
    assert len(da.take_pending(profile_id="alpha")) == 1

    if change == "removed":
        native(root, 30, present=False)
    elif change == "ended":
        if source == "itad":
            itad(root, 60, cut=0)
        else:
            native(root, 60, discount=0)
    elif change == "deleted_deal":
        if source == "itad":
            itad(root, 30, present=False)
        else:
            native(root, 45, discount=25)
    else:
        if source == "itad":
            itad(root, 25)
        else:
            native(root, 25)

    pending = da.take_pending(profile_id="alpha")
    if change == "lower":
        assert len(pending) == 1
    else:
        assert pending == []


def test_unreadable_catalog_does_not_drop_pending_alert(root):
    native(root, 60, discount=0)
    scan()
    native(root, 30)
    scan(1)
    (root / "games_wishlist_psn.json").write_text("{broken", encoding="utf-8")
    assert len(da.take_pending(profile_id="alpha")) == 1
