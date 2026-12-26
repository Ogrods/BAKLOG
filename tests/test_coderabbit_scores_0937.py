# ruff: noqa: F811
"""Regression tests for pre-release review findings."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from clients.steam_client import APP_DETAILS_REFRESH_LIMIT, SteamClient
from clients.steam_metadata import clear_steam_filled_fields
from shared import catalog_sync
from tests.test_prerelease_0937_cache import FRESH, _real_client
from tests.test_prerelease_0937_steam import OLD, env  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def _iso(days=0):
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


@pytest.fixture(autouse=True)
def _reset_catalog_sync():
    catalog_sync.reset()
    yield
    catalog_sync.reset()


@pytest.mark.parametrize("exhausted", ["limit", "failures"])
def test_exhausted_refresh_does_not_return_expired_details(env, monkeypatch, exhausted):
    _, client, calls = _real_client(env, monkeypatch)
    client._write_cache("appdetails", "1", {"success": True, "data": OLD, "fetched_at": _iso(60)})
    client._write_cache("appdetails", "2", {"success": True, "data": FRESH, "fetched_at": _iso(0)})
    if exhausted == "limit":
        client._app_details_refreshes = APP_DETAILS_REFRESH_LIMIT
    else:
        client._app_details_refresh_failures = 2
    assert client.refresh_catalog_app_details(1) is None
    assert client.cached_app_details(1) == OLD
    assert client.refresh_catalog_app_details(2) == FRESH
    assert calls == []


@pytest.mark.parametrize("budget_exhausted", [False, True])
def test_wishlist_failed_refresh_only_fills_missing_fields(env, monkeypatch, budget_exhausted):
    _, client, _ = _real_client(env, monkeypatch)
    fw = importlib.import_module("fetchers.fetch_wishlist")
    stale = {
        "type": "game",
        "name": "Game",
        "genres": [{"description": "Early Access"}],
        "release_date": {"date": "Coming soon", "coming_soon": True},
        "developers": ["Cached Dev"],
    }
    row = {
        "id": 1,
        "appid": 1,
        "store": "wishlist",
        "name": "Game",
        "type": "game",
        "genres": ["Action"],
        "release_date": "1 Dec, 2026",
        "release_coming_soon": False,
        "early_access": False,
        "steam_review_percent": 80,
        "steam_reviews_fetched_at": _iso(),
    }
    env.write("games_wishlist.json", {"games": [row]})
    client._write_cache("appdetails", "1", {"success": True, "data": stale, "fetched_at": _iso(60)})
    if budget_exhausted:
        client._app_details_refreshes = APP_DETAILS_REFRESH_LIMIT
    monkeypatch.setitem(
        SteamClient.get_app_details.__globals__,
        "_get_with_retry",
        MagicMock(side_effect=requests.ConnectionError("offline")),
    )
    monkeypatch.setattr(fw, "fetch_steam_prices", lambda *_: {})
    monkeypatch.setattr(fw, "resolve_env", lambda *a, **k: "x")
    monkeypatch.setattr(fw, "SteamClient", lambda *a, **k: client)
    monkeypatch.setattr(fw, "HltbClient", MagicMock())
    monkeypatch.setattr(fw, "fetch_wishlist_items", lambda *_a: [{"appid": 1}])
    monkeypatch.setattr(fw, "apply_fx_before_wishlist_write", lambda p: p)
    monkeypatch.setattr(sys, "argv", ["fetch_wishlist.py", "--skip-hltb", "--only-new"])
    with patch("dotenv.load_dotenv"):
        assert fw.main() == 0
    out = env.row("games_wishlist.json")
    assert out["genres"] == ["Action"]
    assert out["release_date"] == "1 Dec, 2026"
    assert out["release_coming_soon"] is False
    assert out["early_access"] is False
    assert out["developers"] == ["Cached Dev"]


@pytest.mark.parametrize("mode", ["library", "wishlist"])
@pytest.mark.parametrize("cached_before_sync", [False, True])
def test_store_refresh_protects_legacy_store_metadata(env, mode, cached_before_sync):
    from fetchers._base import carry_enrichment_from_catalog, merge_cached_row

    legacy = {
        "id": "1",
        "store": "gog",
        "name": "Game",
        "steam_appid": 10,
        "genres": ["Action"],
        "developers": ["Old Dev"],
    }
    if cached_before_sync:
        env.write("cache/steam/appdetails/10.json", {"success": True, "data": OLD})
    fresh = {"id": "1", "store": "gog", "name": "Game", "genres": ["Action"]}
    if mode == "library":
        row = merge_cached_row(fresh, legacy, authoritative=frozenset({"genres"}))
    else:
        env.write("games_wishlist_gog.json", {"games": [legacy]})
        row = carry_enrichment_from_catalog([dict(fresh)], Path("games_wishlist_gog.json"))[0]
        # A later rebuild that omits the field must keep the store evidence.
        env.write("games_wishlist_gog.json", {"games": [row]})
        row = carry_enrichment_from_catalog(
            [{"id": "1", "store": "gog", "genres": []}], Path("games_wishlist_gog.json")
        )[0]
    env.write("cache/steam/appdetails/10.json", {"success": True, "data": OLD})
    clear_steam_filled_fields(row)
    assert row["genres"] == ["Action"]
    assert "developers" not in row
    assert "steam_legacy_store_fields" not in row


def test_tags_migrate_legacy_rows_from_details_before_refresh(env, monkeypatch):
    tags = importlib.import_module("enrichers.enrich_steam_tags")
    old = {**OLD, "genres": [{"description": "Early Access"}]}
    env.write("cache/steam/appdetails/10.json", {"success": True, "data": old, "fetched_at": _iso(60)})
    rows = [
        {
            "id": str(i),
            "name": f"Game {i}",
            "store": "gog",
            "steam_appid": 10,
            "genres": ["Early Access"],
            "early_access": True,
            "release_date": "Store date",
        }
        for i in (1, 2)
    ]
    env.write("games_gog.json", {"games": rows})
    env.write("cache/steam_review_map.json", {"gog:1": 10, "gog:2": 10})

    def refresh(self, appid, refresh=False):
        result = {"success": True, "data": FRESH, "fetched_at": _iso()}
        self._write_cache("appdetails", str(appid), result)
        return result

    monkeypatch.setattr(tags.SteamClient, "get_app_details", refresh)
    assert env.run_tags() == 0
    for row in env.read("games_gog.json")["games"]:
        assert row["genres"] == ["Action"]
        assert row["early_access"] is False
        assert row["release_date"] == "Store date"


@pytest.mark.parametrize("score", [None, 70.0])
def test_review_enrichment_clears_previous_automatic_match(env, score):
    env.reviews[20] = score
    row = {
        "id": "1",
        "name": "Game",
        "store": "gog",
        "steam_appid": 10,
        "steam_tags_appid": 10,
        "steam_filled_fields": ["genres"],
        "genres": ["Action"],
        "release_date": "Store date",
        "coop_online": True,
        "protondb_tier": "gold",
        "protondb_appid": 10,
        "image_source": "steam_search",
        "header_image": "https://cdn.akamai.steamstatic.com/steam/apps/10/header.jpg",
    }
    env.write("games_gog.json", {"games": [row]})
    env.write("cache/steam_review_map.json", {"gog:1": 20})
    assert env.run_reviews() == 0
    out = env.row()
    assert out["steam_appid"] == 20
    for key in ("genres", "steam_tags_appid", "coop_online", "protondb_tier", "protondb_appid"):
        assert key not in out, key
    assert out["header_image"] is None
    assert out["steam_cover_reset"] is True
    assert out["release_date"] == "Store date"


def test_unscored_review_keeps_data_for_unchanged_match(env):
    env.reviews[10] = None
    row = {
        "id": "1",
        "name": "Game",
        "store": "gog",
        "steam_appid": 10,
        "steam_tags_appid": 10,
        "steam_filled_fields": ["genres"],
        "genres": ["Action"],
        "protondb_tier": "gold",
    }
    env.write("games_gog.json", {"games": [row]})
    env.write("cache/steam_review_map.json", {"gog:1": 10})
    assert env.run_reviews() == 0
    out = env.row()
    assert out["genres"] == ["Action"]
    assert out["protondb_tier"] == "gold"


def _concurrent(env, base, local_changes, external, role):
    from fetchers._base import catalog_file, write_catalog_text

    rel = Path("games_gog.json")
    env.write(str(rel), {"games": [base]})
    catalog_sync.reset(role)
    rows = json.loads(catalog_file(rel).read_text(encoding="utf-8"))["games"]
    env.write(str(rel), {"games": [external]})
    rows[0].update(local_changes)
    write_catalog_text(rel, json.dumps({"games": rows}))
    return env.row()


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("fetch_gog", (80, 45, "External")),
        ("enrich_steam_reviews", (85, 60, "Local")),
    ],
)
def test_concurrent_reviews_keep_one_complete_summary(env, role, expected):
    base = {
        "id": "1",
        "store": "gog",
        "steam_review_percent": 80,
        "steam_review_count": 40,
        "steam_review_desc": "External",
    }
    external = {**base, "steam_review_count": 45}
    local = {"steam_review_percent": 85, "steam_review_count": 60, "steam_review_desc": "Local"}
    out = _concurrent(env, base, local, external, role)
    assert (out["steam_review_percent"], out["steam_review_count"], out["steam_review_desc"]) == expected


def test_concurrent_failed_review_attempt_keeps_new_score(env):
    base = {"id": "1", "store": "gog", "steam_review_percent": 80, "steam_review_count": 40}
    external = {**base, "steam_reviews_checked_at": _iso()}
    out = _concurrent(env, base, {"steam_review_percent": 85, "steam_review_count": 60}, external, "fetch_gog")
    assert (out["steam_review_percent"], out["steam_review_count"]) == (85, 60)


@pytest.mark.parametrize("new_match", [20, None])
def test_concurrent_protondb_write_does_not_attach_to_new_match(env, new_match):
    base = {"id": "1", "store": "gog", "name": "Game", "steam_appid": 10}
    external = {**base, "steam_appid": new_match, "steam_cover_reset": True}
    local = {"protondb_tier": "gold", "protondb_appid": 10, "hltb_main_hours": 5}
    out = _concurrent(env, base, local, external, "enrich_protondb")
    assert out["steam_appid"] == new_match
    assert "protondb_tier" not in out
    assert "protondb_appid" not in out
    assert out["hltb_main_hours"] == 5


def test_concurrent_rematch_discards_external_old_match_data(env):
    base = {"id": "1", "store": "gog", "name": "Game", "steam_appid": 10}
    external = {
        **base,
        "protondb_tier": "gold",
        "protondb_appid": 10,
        "steam_tags_appid": 10,
        "steam_filled_fields": ["genres"],
        "genres": ["Action"],
    }
    local = {"steam_appid": 20, "steam_cover_reset": True}
    out = _concurrent(env, base, local, external, "enrich_steam_reviews")
    assert out["steam_appid"] == 20
    for key in ("protondb_tier", "protondb_appid", "steam_tags_appid", "genres"):
        assert key not in out, key


def test_concurrent_initial_matches_keep_compatible_protondb_data(env):
    base = {"id": "1", "store": "gog", "name": "Game"}
    external = {**base, "steam_appid": 10, "steam_review_percent": 80}
    local = {"protondb_tier": "gold", "protondb_appid": 10}
    out = _concurrent(env, base, local, external, "enrich_protondb")
    assert out["steam_appid"] == 10
    assert out["protondb_tier"] == "gold"
    assert out["steam_review_percent"] == 80


def test_nintendo_title_search_result_is_shared_by_nsuid(env, monkeypatch):
    mod = importlib.import_module("enrichers.enrich_nintendo_meta")
    nsuid = "70010000019050"
    other = "70010000099999"
    hit = {
        "nsuid": nsuid,
        "title": "AER Memories of Old",
        "gameGenreLabels": ["Adventure"],
        "releaseDate": "2019-08-28T00:00:00.000Z",
    }
    env.write(
        "games_nintendo.json",
        {"games": [{"id": "tx-1", "store": "nintendo", "name": "AER Memories of Old", "genres": []}]},
    )
    env.write(
        "games_wishlist_nintendo.json",
        {
            "games": [
                {
                    "id": "w1",
                    "store": "wishlist",
                    "wishlist_store": "nintendo",
                    "name": "AER",
                    "nintendo_product_id": nsuid,
                },
                {
                    "id": "w2",
                    "store": "wishlist",
                    "wishlist_store": "nintendo",
                    "name": "Other",
                    "nintendo_product_id": other,
                },
            ]
        },
    )
    env.write("cache/nintendo_catalog_map.json", {"nsuid_misses": {nsuid: False, other: False}})
    monkeypatch.setattr(mod, "search_exact_title", lambda *a, **k: hit)
    fetch = MagicMock(return_value={})
    monkeypatch.setattr(mod, "fetch_records", fetch)
    monkeypatch.setattr(mod, "RESOLVE_DELAY_SEC", 0)
    assert mod.main([]) == 0
    wish = env.read("games_wishlist_nintendo.json")["games"]
    assert wish[0]["nintendo_nsuid"] == nsuid
    assert wish[0]["genres"] == ["Adventure"]
    assert not wish[1].get("nintendo_nsuid")
    assert json.loads(mod.mapping_file().read_text(encoding="utf-8"))["nsuid_misses"] == {other: False}
    assert fetch.call_count == 0


def test_nintendo_browser_replay_timeout_is_seconds(monkeypatch):
    from fetchers import fetch_nintendo_wishlist as nw

    monkeypatch.setattr(nw, "_graphql_auth_ready", lambda *_: True)
    monkeypatch.setattr(nw, "_build_graphql_auth_headers", lambda *_: {})
    page = MagicMock()
    page.evaluate.side_effect = TimeoutError("stalled")
    auth = {}
    assert nw._direct_wishlist_graphql_via_page(page, auth) is None
    assert page.evaluate.call_args.kwargs["timeout"] == 30
    assert auth["_page_direct_debug"]["error"] == "stalled"


def test_cloud_restore_preserves_omitted_same_match_enrichment(env):
    from shared.cloud_mirror import _merge_catalog_docs

    local = {
        "id": "1",
        "store": "gog",
        "steam_appid": 10,
        "steam_tags_appid": 10,
        "steam_filled_fields": ["developers", "genres"],
        "developers": ["Dev"],
        "genres": ["Action"],
    }
    remote = {
        "id": "1",
        "store": "gog",
        "steam_appid": 10,
        "steam_tags_appid": 10,
        "steam_filled_fields": ["genres"],
        "genres": ["Action"],
    }

    def merge(r):
        return _merge_catalog_docs({"games": [local]}, {"games": [r]}, filename="games_gog.json")["games"][0]

    out = merge(remote)
    assert out["developers"] == ["Dev"]
    assert out["steam_filled_fields"] == ["developers", "genres"]

    # The remote copy cleared the match and later matched the same app again.
    cleared = dict(local)
    clear_steam_filled_fields(cleared)
    rematched = {
        **cleared,
        "steam_tags_appid": 10,
        "steam_filled_fields": ["genres"],
        "genres": ["Action"],
    }
    out = merge(rematched)
    assert "developers" not in out
    assert out["genres"] == ["Action"]

    out = merge({**remote, "developers": None})
    assert out["developers"] is None


@pytest.mark.parametrize("mode", ["enrich", "no_work", "cached_skip"])
def test_cover_reset_survives_interruption(env, monkeypatch, capsys, mode):
    from tests.test_prerelease_0937_covers import _covers

    mod = importlib.import_module("enrichers.enrich_cross_store_images")
    row = {"id": "1", "name": "Game", "store": "gog", "steam_appid": 20, "steam_cover_reset": True}
    if mode != "enrich":
        row.update(header_image="https://store.example/h.jpg", library_image="https://store.example/l.jpg")
    rows = [row]
    misses = ["gog:1"]
    if mode == "cached_skip":
        rows.append({"id": "2", "name": "Other", "store": "gog"})
        misses.append("gog:2")
    env.write("games_gog.json", {"games": rows})
    env.write("cache/steam_review_map.json", {"gog:1": 20})
    env.write("cache/cross_store_images_meta.json", {"no_steam_match": misses})

    original = mod.write_catalog_text

    def interrupted(*a, **k):
        raise KeyboardInterrupt()

    monkeypatch.setattr(mod, "write_catalog_text", interrupted)
    with pytest.raises(KeyboardInterrupt):
        _covers(env, monkeypatch)
    expected = {
        "enrich": "enriching",
        "no_work": "nothing to enrich",
        "cached_skip": "all are cached as",
    }[mode]
    assert expected in capsys.readouterr().out
    assert env.row().get("steam_cover_reset") is True
    assert "gog:1" not in env.read("cache/cross_store_images_meta.json")["no_steam_match"]

    monkeypatch.setattr(mod, "write_catalog_text", original)
    assert _covers(env, monkeypatch) == 0
    assert "steam_cover_reset" not in env.row()
    if mode == "enrich":
        assert "/20/" in env.row()["header_image"]


def test_retained_wishlist_prices_are_marked_until_verified():
    from fetchers._base import overlay_wishlist_prices, preserve_wishlist_prices, refreshed_wishlist_prices

    sale = {"id": 1, "price": "$10", "price_initial": "$20", "discount_percent": 50, "currency": "USD"}
    kept = overlay_wishlist_prices(sale, None)
    assert kept["price"] == "$10"
    assert kept["discount_percent"] == 50
    assert kept["price_unverified_since"]
    again = overlay_wishlist_prices(kept, {"price": None})
    assert again["price_unverified_since"] == kept["price_unverified_since"]

    verified = overlay_wishlist_prices(again, dict(sale))
    assert "price_unverified_since" not in verified

    rebuilt = preserve_wishlist_prices({"id": 1, "price": None}, kept)
    assert rebuilt["price_unverified_since"] == kept["price_unverified_since"]
    fresh = refreshed_wishlist_prices(dict(sale), kept)
    assert "price_unverified_since" not in fresh
    assert "price_unverified_since" not in overlay_wishlist_prices({"id": 2}, None)


@pytest.mark.parametrize(
    ("age_hours", "since_hours", "due"),
    [
        (5, 5, False),
        (7, 7, True),
        (7, None, False),
        (7, 80, False),
        (25, 80, True),
    ],
)
def test_scheduler_retries_retained_wishlist_prices(tmp_path, monkeypatch, age_hours, since_hours, due):
    import scheduler as sched
    from fetchers.registry import WISHLIST_JSON_BY_KEY

    now = time.time()
    row = {"id": 1, "price": "$10", "discount_percent": 50}
    if since_hours is not None:
        row["price_unverified_since"] = datetime.fromtimestamp(now - since_hours * 3600, UTC).isoformat()
    path = tmp_path / "wishlist.json"
    path.write_text(
        json.dumps(
            {
                "fetched_at": datetime.fromtimestamp(now - age_hours * 3600, UTC).isoformat(),
                "games": [row],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sched, "catalog_path", lambda *a, **k: path)
    monkeypatch.setattr(sched, "runs_dir", lambda **k: tmp_path / "runs")
    monkeypatch.setattr(sched, "personal_dir", lambda **k: tmp_path / "data")
    key = "wishlistPsn"
    assert key in WISHLIST_JSON_BY_KEY
    manager = MagicMock()
    manager.snapshot.return_value = {"active": None, "queue": [], "history": []}
    s = sched.BackgroundScheduler(
        manager=manager,
        fetchers={key: {"group": "wishlist", "requires": [], "platforms": []}},
        missing_requirements=lambda reqs: [],
        is_pro_fn=lambda: True,
        connected_fn=lambda *_: True,
    )
    picked = s._pick_stalest("test", s._load_config("test"), now, [])
    assert (picked == key) is due
    # Recording a completed run still sees the catalog's actual write time.
    assert s._catalog_age_for_key(key, "test", now) == pytest.approx(age_hours * 3600, abs=1)


@pytest.mark.parametrize("store", ["epic", "gog", "humble", "nintendo", "psn", "ubisoft", "xbox"])
def test_rebuilt_wishlist_keeps_steam_genres_and_release_date(env, store):
    from fetchers._base import carry_enrichment_from_catalog

    rel = Path(f"games_wishlist_{store}.json")
    prior = {
        "id": "1",
        "store": "wishlist",
        "wishlist_store": store,
        "steam_tags_appid": 10,
        "steam_filled_fields": ["genres", "release_date"],
        "genres": ["Action"],
        "release_date": "Mar 15, 2020",
    }
    env.write(str(rel), {"games": [prior]})
    out = carry_enrichment_from_catalog(
        [{"id": "1", "store": "wishlist", "wishlist_store": store, "genres": [], "release_date": None}],
        rel,
    )[0]
    assert out["genres"] == ["Action"]
    assert out["release_date"] == "Mar 15, 2020"
    assert out["steam_filled_fields"] == ["genres", "release_date"]

    supplied = carry_enrichment_from_catalog(
        [{"id": "1", "store": "wishlist", "wishlist_store": store, "genres": ["Puzzle"], "release_date": "2021"}],
        rel,
    )[0]
    assert supplied["genres"] == ["Puzzle"]
    assert supplied["release_date"] == "2021"
    assert "steam_filled_fields" not in supplied


@pytest.mark.skipif(os.name != "nt", reason="Windows worktree helper")
@pytest.mark.parametrize("mode", ["local", "ambiguous_tag"])
def test_new_worktree_resolves_base_ref(tmp_path, mode):
    from tests.test_ci_release_tooling import _commit, _git

    ps = shutil.which("pwsh") or shutil.which("powershell")
    if not ps:
        pytest.skip("PowerShell not available")
    origin = tmp_path / "origin.git"
    origin.mkdir()
    _git(origin, "init", "-q", "--bare", "-b", "main")
    repo = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(origin), str(repo))
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _git(repo, "checkout", "-qb", "main")
    (repo / "scripts").mkdir()
    shutil.copyfile(ROOT / "scripts" / "new-worktree.ps1", repo / "scripts" / "new-worktree.ps1")
    _commit(repo, "base", "base.txt")
    _git(repo, "push", "-qu", "origin", "main")
    remote_head = _git(repo, "rev-parse", "HEAD").strip()
    _commit(repo, "local", "local.txt")
    local_head = _git(repo, "rev-parse", "HEAD").strip()
    if mode == "local":
        _git(repo, "branch", "local-only")
        source, expected = "local-only", local_head
    else:
        _git(repo, "tag", "origin/main")
        source, expected = "main", remote_head

    script = str(repo / "scripts" / "new-worktree.ps1").replace("'", "''")
    command = f"$PSNativeCommandUseErrorActionPreference = $true; & '{script}' chore/test-base -From {source} -NoLink"
    result = subprocess.run(
        [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60,
        env={k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    created = tmp_path / "baklog-test-base"
    assert _git(created, "rev-parse", "HEAD").strip() == expected
