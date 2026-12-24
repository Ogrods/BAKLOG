"""Tests for EaClient Juno Bearer mode, multi-storefront queries, and pagination."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from clients.ea_client import JUNO_STOREFRONTS, EaAuthError, EaClient


def _make_resp(payload: dict, *, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = "{}"
    resp.json.return_value = payload
    return resp


def test_bearer_mode_requires_token() -> None:
    with pytest.raises(EaAuthError):
        EaClient("")
    with pytest.raises(EaAuthError):
        EaClient("   ")


def test_client_sets_juno_desktop_headers_and_strips_bearer_prefix() -> None:
    client = EaClient("Bearer  rs256.jwt.token ")
    assert client._access_token == "rs256.jwt.token"
    assert client.session.headers["Authorization"] == "Bearer rs256.jwt.token"
    assert client.session.headers["x-client-id"] == "EAX-JUNO-CLIENT"
    assert client.session.headers["x-sal-features"] == "cn-hkd"
    assert "Chrome/" in client.session.headers["User-Agent"]


def test_probe_owned_games_rejects_null_me() -> None:
    client = EaClient("tok")
    client.session = MagicMock()
    client.session.post.return_value = _make_resp({"data": {"me": None}})
    with pytest.raises(EaAuthError, match="not authenticated"):
        client.probe_owned_games()


def test_probe_owned_games_succeeds_with_me_object() -> None:
    client = EaClient("tok")
    client.session = MagicMock()
    client.session.post.return_value = _make_resp(
        {"data": {"me": {"ownedGameProducts": {"next": None, "items": []}}}}
    )
    client.probe_owned_games()


def test_get_owned_games_queries_all_storefronts_and_paginates() -> None:
    calls: list[dict] = []

    def fake_post(url, json=None, timeout=60):
        q = (json or {}).get("query", "")
        nxt = (json or {}).get("variables", {}).get("next")
        calls.append({"url": url, "query": q, "next": nxt, "timeout": timeout})

        if "storefronts: [EA]" in q and nxt == "0":
            return _make_resp(
                {
                    "data": {
                        "me": {
                            "ownedGameProducts": {
                                "next": "cursor-ea-2",
                                "items": [
                                    {
                                        "originOfferId": "DR:235664600",
                                        "product": {"name": "SimCity 2000", "gameSlug": "simcity-2000"},
                                    }
                                ],
                            }
                        }
                    }
                }
            )
        if "storefronts: [EA]" in q and nxt == "cursor-ea-2":
            return _make_resp(
                {
                    "data": {
                        "me": {
                            "ownedGameProducts": {
                                "next": None,
                                "items": [],
                            }
                        }
                    }
                }
            )
        if "storefronts: [STEAM]" in q:
            return _make_resp(
                {
                    "data": {
                        "me": {
                            "ownedGameProducts": {
                                "next": None,
                                "items": [
                                    {
                                        "originOfferId": "Origin.OFR.50.0001456",
                                        "product": {"name": "Titanfall 2", "gameSlug": "titanfall-2"},
                                    },
                                    {
                                        "originOfferId": "DR:231255400",
                                        "product": None,
                                    },
                                ],
                            }
                        }
                    }
                }
            )
        if "storefronts: [EPIC]" in q:
            return _make_resp(
                {
                    "data": {
                        "me": {
                            "ownedGameProducts": {
                                "next": None,
                                "items": [],
                            }
                        }
                    }
                }
            )
        raise AssertionError(f"unexpected query/next: {nxt} / {q}")

    client = EaClient("tok")
    client.session = MagicMock()
    client.session.post = fake_post

    items = client.get_owned_games()
    assert len(items) == 3
    assert [i["originOfferId"] for i in items] == [
        "DR:235664600",
        "Origin.OFR.50.0001456",
        "DR:231255400",
    ]
    assert {i["_queried_storefront"] for i in items} == {"EA", "STEAM"}
    assert len(JUNO_STOREFRONTS) == 3
    requested = [
        (next(sf for sf in JUNO_STOREFRONTS if f"storefronts: [{sf}]" in c["query"]), c["next"])
        for c in calls
    ]
    assert requested == [("EA", "0"), ("EA", "cursor-ea-2"), ("STEAM", "0"), ("EPIC", "0")]


def test_page_limit_with_pending_cursor_refuses_partial_library(monkeypatch) -> None:
    monkeypatch.setattr("clients.ea_client.MAX_PAGES_PER_STOREFRONT", 2)
    pages = iter(range(100))

    def fake_post(url, json=None, timeout=60):
        n = next(pages)
        return _make_resp(
            {
                "data": {
                    "me": {
                        "ownedGameProducts": {
                            "next": f"cursor-{n + 1}",
                            "items": [{"originOfferId": f"id-{n}", "product": {"name": f"Game {n}"}}],
                        }
                    }
                }
            }
        )

    client = EaClient("tok")
    client.session = MagicMock()
    client.session.post = fake_post

    with pytest.raises(EaAuthError, match="refusing a partial library"):
        client.get_owned_games(storefronts=("EA",))


def test_terminal_page_at_limit_succeeds(monkeypatch) -> None:
    monkeypatch.setattr("clients.ea_client.MAX_PAGES_PER_STOREFRONT", 2)
    responses = iter(["cursor-1", None])

    def fake_post(url, json=None, timeout=60):
        nxt = next(responses)
        return _make_resp(
            {
                "data": {
                    "me": {
                        "ownedGameProducts": {
                            "next": nxt,
                            "items": [{"originOfferId": f"id-{nxt}", "product": {"name": "Game"}}],
                        }
                    }
                }
            }
        )

    client = EaClient("tok")
    client.session = MagicMock()
    client.session.post = fake_post

    assert len(client.get_owned_games(storefronts=("EA",))) == 2


def test_graphql_post_treats_empty_401_as_auth_error() -> None:
    def fake_post(url, json=None, timeout=60):
        resp = MagicMock()
        resp.status_code = 401
        resp.text = ""
        resp.json.side_effect = ValueError("no json")
        return resp

    client = EaClient("tok")
    client.session = MagicMock()
    client.session.post = fake_post

    with pytest.raises(EaAuthError, match="unauthorized \\(401\\)"):
        client.probe_owned_games()


def test_get_owned_games_refuses_unfiltered_fallback_on_schema_error() -> None:
    def fake_post(url, json=None, timeout=60):
        q = (json or {}).get("query", "")
        if "baseItem" in q:
            return _make_resp(
                {"errors": [{"message": "Graphql validation error: Cannot query field 'baseItem'"}]}
            )
        return _make_resp({"data": {"me": {"ownedGameProducts": {"next": None, "items": []}}}})

    client = EaClient("tok")
    client.session = MagicMock()
    client.session.post = fake_post

    with pytest.raises(EaAuthError, match="refusing unfiltered library rows"):
        client.get_owned_games(storefronts=("EA",))


def test_get_play_times_chunks_slugs() -> None:
    batches: list[list[str]] = []

    def fake_post(url, json=None, timeout=60):
        slugs = (json or {}).get("variables", {}).get("gameSlugs", [])
        batches.append(list(slugs))
        return _make_resp(
            {
                "data": {
                    "me": {
                        "recentGames": {
                            "items": [
                                {
                                    "gameSlug": slugs[0],
                                    "totalPlayTimeSeconds": 3600,
                                    "lastSessionEndDate": "2026-11-01T00:00:00Z",
                                }
                            ]
                        }
                    }
                }
            }
        )

    client = EaClient("tok")
    client.session = MagicMock()
    client.session.post = fake_post

    slugs = [f"slug-{i}" for i in range(160)]
    rows = client.get_play_times(slugs)
    assert batches == [slugs[0:75], slugs[75:150], slugs[150:160]]
    assert len(rows) == 3