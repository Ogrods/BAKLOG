from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from psnawp_api.core import PSNAWPAuthenticationError

from clients import psn_client
from clients.psn_client import PsnClient
from fetchers import _base, fetch_psn


class FakePsn:
    def __init__(self):
        self.fallback = False
        self.locked = set()
        self.bad_purchase_response = None
        self.auth_error = False
        self.purchased = False

    def title_stats(self, limit=None):
        return iter(())

    def trophy_titles(self, limit=None):
        return iter(())

    def game_entitlements(self, limit=None):
        if self.auth_error:
            raise PSNAWPAuthenticationError("expired")
        for i, name in enumerate(("Alpha", "Beta"), 1):
            tid = f"PPSA0000{i}_00"
            item = {
                "titleMeta": {"titleId": tid, "name": name},
                "conceptMeta": {"conceptId": str(i)},
                "gameMeta": {"name": name},
            }
            if not self.fallback:
                item["activeFlag"] = tid not in self.locked
                item["rewardMeta"] = {"retentionPolicy": 2}
            yield item

    def get(self, *, url, params, headers, timeout):
        variables = json.loads(params["variables"])
        games = []
        if variables["membership"] == "NONE" and self.bad_purchase_response is not None:
            return SimpleNamespace(json=lambda: self.bad_purchase_response)
        for i in (1, 2):
            tid = f"PPSA0000{i}_00"
            membership = "NONE" if self.purchased else "PS_PLUS"
            active = tid not in self.locked
            if variables["membership"] == membership and variables["isActive"] == active:
                games.append({"titleId": tid, "conceptId": str(i), "isActive": active})
        return SimpleNamespace(
            json=lambda: {"data": {"purchasedTitlesRetrieve": {"games": games, "pageInfo": {"isLast": True}}}}
        )


@pytest.fixture
def sync(tmp_path, monkeypatch):
    catalog = tmp_path / "games_psn.json"
    personal = tmp_path / "personal.json"
    personal.write_text(json.dumps({"personal": {}}), encoding="utf-8")
    api = FakePsn()
    client = object.__new__(PsnClient)
    client._client = api
    client._psnawp = SimpleNamespace(authenticator=api)
    client.validate_session = lambda: "tester"
    invalid = MagicMock()

    monkeypatch.setattr(_base, "personal_path", lambda: personal)
    monkeypatch.setattr(_base, "resolve_catalog_path", lambda p: catalog)
    monkeypatch.setattr(fetch_psn, "catalog_file", lambda p: catalog)
    monkeypatch.setattr(fetch_psn, "write_catalog_text", lambda p, text: catalog.write_text(text, encoding="utf-8"))
    monkeypatch.setattr(fetch_psn, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(fetch_psn, "resolve_env", lambda *a, **k: "test-token")
    monkeypatch.setattr(fetch_psn, "PsnClient", lambda *a, **k: client)
    monkeypatch.setattr(fetch_psn, "HltbClient", MagicMock())
    monkeypatch.setattr(fetch_psn, "run_with_heartbeat", lambda fn, *a, **k: fn())
    monkeypatch.setattr(fetch_psn, "mark_invalid", invalid)

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["fetch_psn", "--skip-hltb", *args])
        return fetch_psn.main()

    def saved():
        return json.loads(catalog.read_text(encoding="utf-8"))

    return SimpleNamespace(api=api, client=client, run=run, saved=saved, invalid=invalid)


def flags(data):
    return {g["name"]: (g.get("psn_plus"), g.get("psn_locked")) for g in data["games"]}


def test_single_title_refresh_does_not_skip_other_license_updates(sync):
    assert sync.run() == 0
    sync.api.locked.add("PPSA00002_00")
    assert sync.run("--id", "PPSA00001_00") == 0
    assert sync.saved()["license_fingerprint"] is None
    assert flags(sync.saved())["Beta"] == (True, False)

    assert sync.run("--only-new") == 0
    assert flags(sync.saved())["Beta"] == (True, True)
    assert sync.saved()["license_fingerprint"]


def test_fallback_license_changes_trigger_incremental_sync(sync):
    sync.api.fallback = True
    assert sync.run() == 0
    first = sync.saved()["license_fingerprint"]
    assert first.startswith("fallback-")
    assert sync.client.probe_library_fingerprint()[2] == first

    sync.api.locked.add("PPSA00002_00")
    assert sync.run("--only-new") == 0
    assert flags(sync.saved())["Beta"] == (True, True)
    assert sync.saved()["license_fingerprint"] != first


@pytest.mark.parametrize(
    "bad_response",
    [
        {"errors": [{"message": "temporary failure"}]},
        {"data": None},
        {"data": {"purchasedTitlesRetrieve": None}},
        {"data": {"purchasedTitlesRetrieve": {"games": None}}},
        {
            "errors": [{"message": "partial failure"}],
            "data": {"purchasedTitlesRetrieve": {"games": []}},
        },
    ],
)
def test_incomplete_fallback_preserves_licenses_and_retries(sync, bad_response):
    sync.api.fallback = True
    sync.api.purchased = True
    assert sync.run() == 0
    before = flags(sync.saved())
    assert before["Alpha"] == (False, False)

    sync.api.purchased = False
    sync.api.locked.add("PPSA00001_00")
    sync.api.bad_purchase_response = bad_response
    assert sync.run("--refresh") == 0
    assert flags(sync.saved()) == before
    assert sync.saved()["license_fingerprint"] is None

    sync.api.bad_purchase_response = None
    assert sync.run("--only-new") == 0
    assert flags(sync.saved())["Alpha"] == (True, True)
    assert sync.saved()["license_fingerprint"]


def test_fallback_pagination_limit_discards_partial_licenses(sync, monkeypatch):
    sync.api.fallback = True
    monkeypatch.setattr(psn_client, "PURCHASED_PAGE_SIZE", 1)

    def get(**kwargs):
        return SimpleNamespace(
            json=lambda: {
                "data": {
                    "purchasedTitlesRetrieve": {
                        "games": [{"titleId": "PPSA00001_00", "isActive": True}],
                        "pageInfo": {"isLast": False},
                    }
                }
            }
        )

    sync.api.get = get
    assert sync.client._purchased_license_index() is None


def test_probe_authentication_failure_returns_auth_exit(sync):
    assert sync.run() == 0
    sync.api.auth_error = True
    assert sync.run("--only-new") == 4
    sync.invalid.assert_called_once()
