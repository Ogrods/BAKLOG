"""Offline end-to-end checks for incomplete Humble syncs and auth classification."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from fetchers import _base
from fetchers import fetch_humble as fh


def _game(i: int) -> dict:
    return {
        "contentId": f"game_{i}",
        "title": f"Game {i}",
        "type": "steam",
        "itemType": "content-entitlement",
    }


def _page(page: int, total: int, ids: list[int]) -> dict:
    return {
        "status": 200,
        "text": json.dumps(
            {
                "results": [_game(i) for i in ids],
                "pagination": {"page": page, "totalPages": total, "totalDocs": 4},
                "success": True,
            }
        ),
    }


def _detail(ids: list[int]) -> dict:
    return {
        "status": 200,
        "text": "1:" + json.dumps(
            {"userLibraryItem": {"id": "order", "entitlements": {"keys": [_game(i) for i in ids]}}}
        ),
    }


@pytest.fixture
def sync(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("shared.profile_paths.profile_root", lambda profile_id=None: tmp_path)
    monkeypatch.setattr(_base, "load_dropped_ids", lambda *a, **k: {})

    page = SimpleNamespace(
        url=fh.LIBRARY_URL,
        wait_for_timeout=lambda _ms: None,
        evaluate=lambda *a, **k: 1,
    )
    ctx = SimpleNamespace(
        pages=[page],
        request=SimpleNamespace(
            get=lambda *a, **k: SimpleNamespace(status=500, text=lambda: "")
        ),
    )
    state = SimpleNamespace(
        actions={},
        rsc={},
        calls=[],
        invalid=[],
        catalog=tmp_path / "games_humble.json",
    )
    state.rsc["/home/library"] = {
        "status": 200,
        "text": "1:" + json.dumps({"bundleItems": [{"id": "one"}, {"id": "two"}]}),
    }
    state.rsc["/home/library/one"] = _detail([1, 2])
    state.rsc["/home/library/two"] = _detail([3])

    def action(_page_obj, **kwargs):
        state.calls.append(("action", kwargs["page_num"], kwargs["cursor"]))
        result = state.actions[kwargs["page_num"]]
        if isinstance(result, list):
            result = result.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def rsc(_page_obj, path):
        state.calls.append(("rsc", path))
        return state.rsc[path]

    monkeypatch.setattr(fh, "profile_dir", lambda _p: tmp_path)
    monkeypatch.setattr("auth.cdp_browser.launch_persistent_profile", lambda *a, **k: ctx)
    monkeypatch.setattr("auth.cdp_browser.close_browser_bounded", lambda *a, **k: None)
    monkeypatch.setattr(
        "auth.connect_extractors.restore_humble_session_cookies", lambda *a, **k: False
    )
    monkeypatch.setattr(fh, "_pick_humble_library_page", lambda _ctx: page)
    monkeypatch.setattr(fh, "_goto_humble_library", lambda p, _ctx: p)
    monkeypatch.setattr(fh, "_rebind_live_library_page", lambda _ctx, p: p)
    monkeypatch.setattr(fh, "_page_is_humble_library", lambda _p: True)
    monkeypatch.setattr(fh, "_page_on_cloudflare", lambda _p: False)
    monkeypatch.setattr(fh, "_page_looks_signed_out", lambda _p: False)
    monkeypatch.setattr(fh, "_wait_library_ready", lambda _p: None)
    monkeypatch.setattr(fh, "_page_evaluate_alive", lambda _p: True)
    monkeypatch.setattr(fh, "_discover_action_id_on_page", lambda _p: "action")
    monkeypatch.setattr(fh, "_in_page_library_action", action)
    monkeypatch.setattr(fh, "_in_page_rsc_get", rsc)
    monkeypatch.setattr(fh.time, "sleep", lambda _s: None)
    monkeypatch.setattr(fh, "load_dotenv", lambda: None)
    monkeypatch.setattr(fh, "mark_invalid", lambda *a, **k: state.invalid.append(a))

    existing = []
    for i in range(1, 5):
        item = fh.item_from_result(_game(i))
        row = fh._build_row(item, None)
        row["last_seen"] = "2026-01-01T00:00:00+00:00"
        existing.append(row)
    state.existing = existing
    state.catalog.write_text(
        json.dumps({"store": "humble", "game_count": len(existing), "games": existing}),
        encoding="utf-8",
    )

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["fetch_humble.py", *args])
        return fh.main()

    def rows():
        data = json.loads(state.catalog.read_text(encoding="utf-8"))
        return {g["humble_id"]: g for g in data["games"]}

    state.run = run
    state.rows = rows
    state.fallback_used = lambda: ("rsc", "/home/library") in state.calls
    return state


@pytest.mark.parametrize(
    "scenario",
    [
        "stalled",
        "duplicate_page",
        "unreadable_later_page",
        "page_limit",
        "fallback_500",
        "fallback_detail_failed",
        "fallback_empty_action",
    ],
)
def test_incomplete_sync_preserves_existing_rows(sync, monkeypatch, scenario):
    sync.actions = {1: _page(1, 2, [1, 2, 3]), 2: _page(1, 2, [1, 2, 3])}
    if scenario == "duplicate_page":
        sync.actions[2] = _page(2, 2, [1, 2, 3])
    elif scenario == "unreadable_later_page":
        sync.actions[2] = {"status": 200, "text": "unexpected response"}
    elif scenario == "page_limit":
        monkeypatch.setattr(fh, "_ACTION_MAX_PAGES", 1)
    elif scenario.startswith("fallback"):
        sync.actions = {1: _page(1, 2, [1]), 2: {"status": 500, "text": "server error"}}
        if scenario == "fallback_detail_failed":
            sync.rsc["/home/library/one"] = _detail([1, 2, 3])
            sync.rsc["/home/library/two"] = {"status": 500, "text": "server error"}
        elif scenario == "fallback_empty_action":
            sync.actions = {1: {"status": 200, "text": ""}}

    assert sync.run() == 0
    rows = sync.rows()
    assert set(rows) == {f"game_{i}" for i in range(1, 5)}
    assert not rows["game_4"].get("stale")
    assert rows["game_4"] == sync.existing[3]
    if scenario.startswith("fallback"):
        assert sync.fallback_used()


def test_incomplete_rebuild_keeps_existing_rows(sync):
    sync.actions = {1: _page(1, 2, [1, 2, 3]), 2: _page(1, 2, [1, 2, 3])}
    assert sync.run("--no-carry") == 0
    assert sync.rows()["game_4"] == sync.existing[3]


def test_complete_sync_still_marks_missing_rows(sync):
    sync.actions = {1: _page(1, 2, [1, 2]), 2: _page(2, 2, [3])}
    assert sync.run() == 0
    rows = sync.rows()
    assert rows["game_4"]["stale"] is True
    assert not rows["game_1"].get("stale")
    assert not sync.fallback_used()


@pytest.mark.parametrize(
    "body",
    [
        '1:E{"digest":"36894014359"}',
        "request 403 failed",
        "upstream error while reading expired key",
        "https://auth.humblebundle.com/login",
    ],
)
@pytest.mark.parametrize("retry", [False, True])
def test_server_error_body_does_not_prevent_fallback(sync, body, retry):
    error = {"status": 500, "text": body}
    sync.actions = {1: error}
    if retry:
        sync.actions = {1: [RuntimeError("Session with given id not found"), error]}
    assert sync.run() == 0
    assert sync.fallback_used()
    assert sync.invalid == []


@pytest.mark.parametrize("body", ["request 401", "request 403", "expired key"])
def test_server_error_without_fallback_exits_as_error(sync, body):
    sync.actions = {1: {"status": 500, "text": body}}
    sync.rsc["/home/library"] = {"status": 200, "text": ""}
    before = sync.catalog.read_text(encoding="utf-8")
    assert sync.run() == 1
    assert sync.invalid == []
    assert sync.catalog.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("retry", [False, True])
def test_auth_status_skips_fallback_and_exits_auth(sync, status, retry):
    error = {"status": status, "text": "denied"}
    sync.actions = {1: error}
    if retry:
        sync.actions = {1: [RuntimeError("Session with given id not found"), error]}
    before = sync.catalog.read_text(encoding="utf-8")
    assert sync.run() == 4
    assert not sync.fallback_used()
    assert sync.invalid == [("humble",)]
    assert sync.catalog.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("status", [401, 403])
def test_fallback_auth_status_exits_auth(sync, status):
    sync.actions = {1: {"status": 500, "text": "server error"}}
    sync.rsc["/home/library/two"] = {"status": status, "text": "denied"}
    assert sync.run() == 4
    assert sync.invalid == [("humble",)]
