"""Offline HLTB enrichment checks through the howlongtobeatpy HTTP layer."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests


@pytest.fixture
def hltb_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from howlongtobeatpy.HTMLRequests import HTMLRequests

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("shared.profile_paths.profile_root", lambda profile_id=None: tmp_path)
    enrich = importlib.import_module("enrichers.enrich_hltb")
    client_mod = importlib.import_module("clients.hltb_client")
    monkeypatch.setattr(enrich, "HltbClient", client_mod.HltbClient)
    monkeypatch.setattr(enrich.time, "sleep", lambda _s: None)
    monkeypatch.setattr(sys, "argv", ["enrich_hltb.py"])

    state = SimpleNamespace(
        status=200,
        body=json.dumps({"data": []}),
        responses=[],
        searches=0,
        home_status=200,
        token_status=200,
        enrich=enrich,
    )

    def response(status, text):
        resp = requests.Response()
        resp.status_code = status
        resp._content = text.encode("utf-8")
        resp.encoding = "utf-8"
        return resp

    def get(url, *args, **kwargs):
        if "/init" in url:
            return response(
                state.token_status,
                json.dumps({"token": "test-token", "hpKey": "testKey", "hpVal": "testValue"}),
            )
        return response(state.home_status, "<html></html>")

    def post(url, *args, **kwargs):
        state.searches += 1
        status, body = state.responses.pop(0) if state.responses else (state.status, state.body)
        return response(status, body)

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", post)
    if hasattr(HTMLRequests, "_get_session"):
        monkeypatch.setattr(
            HTMLRequests, "_get_session", staticmethod(lambda: SimpleNamespace(get=get, post=post))
        )
    for name, value in (("CACHED_SEARCH_INFO", None), ("SEARCH_URL", HTMLRequests.SEARCH_URL)):
        if hasattr(HTMLRequests, name):
            monkeypatch.setattr(HTMLRequests, name, value)
    logger = HTMLRequests.CUSTOM_LOGGER
    monkeypatch.setattr(logger, "disabled", True)

    def set_games(count):
        games = [
            {"id": str(i), "name": f"Game {i}", "hltb_main_hours": None}
            for i in range(1, count + 1)
        ]
        (tmp_path / "games_steam.json").write_text(json.dumps({"games": games}), encoding="utf-8")

    def mapping():
        path = enrich.mapping_file()
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return {k: v for k, v in data.items() if k != "fetched_at"}

    state.set_games = set_games
    state.mapping = mapping
    set_games(40)
    return state


@pytest.mark.parametrize("status", [403, 429, 500, 503])
def test_http_outage_does_not_cache_misses(hltb_run, status):
    hltb_run.status = status
    hltb_run.body = "<html>unavailable</html>"
    assert hltb_run.enrich.main() == 1
    assert hltb_run.mapping() == {}
    assert hltb_run.searches == hltb_run.enrich.CONSECUTIVE_ERROR_ABORT


def test_full_service_outage_on_small_library_can_be_retried(hltb_run):
    hltb_run.set_games(2)
    hltb_run.status = 503
    hltb_run.home_status = 503
    hltb_run.token_status = 503
    hltb_run.body = "unavailable"
    hltb_run.enrich.main()
    assert hltb_run.mapping() == {}

    hltb_run.status = 200
    hltb_run.home_status = 200
    hltb_run.token_status = 200
    hltb_run.responses = [
        (200, json.dumps({"data": [{"game_id": i, "game_name": f"Game {i}", "comp_main": 3600}]}))
        for i in (1, 2)
    ]
    assert hltb_run.enrich.main() == 0
    assert set(hltb_run.mapping()) == {"steam:1", "steam:2"}
    assert all(isinstance(v, dict) for v in hltb_run.mapping().values())


def test_successful_empty_search_is_cached_as_miss(hltb_run):
    hltb_run.set_games(3)
    hltb_run.responses = [
        (500, "unavailable"),
        (200, json.dumps({"data": []})),
        (200, json.dumps({"data": [{"game_id": 3, "game_name": "Game 3", "comp_main": 7200}]})),
    ]
    assert hltb_run.enrich.main() == 0
    mapping = hltb_run.mapping()
    assert "steam:1" not in mapping
    assert mapping["steam:2"] is False
    assert mapping["steam:3"]["hltb_main_hours"] == 2.0
