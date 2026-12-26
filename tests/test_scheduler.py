"""Unit tests for the pro-tier background refresh scheduler."""

from __future__ import annotations

import json
import time
from unittest.mock import patch

import pytest

import scheduler as sched

FETCHERS = {
    "steam": {
        "group": "library",
        "metaKey": "steam",
        "requires": [],
        "platforms": [],
        "refreshArgs": ["--refresh"],
    },
    "gog": {
        "group": "library",
        "metaKey": "gog",
        "requires": [],
        "platforms": [],
        "refreshArgs": [],  # no refresh support -> full fetch
    },
    "hltb": {  # enricher, never eligible
        "group": "enrich",
        "metaKey": "hltb",
        "requires": [],
        "platforms": [],
    },
    "itad": {  # prices: only via the deal alerts opt-in
        "group": "prices",
        "metaKey": "itad",
        "requires": [],
        "platforms": [],
    },
    "claims": {
        "group": "prices",
        "metaKey": "claims",
        "requires": [],
        "platforms": [],
    },
}


class FakeManager:
    def __init__(self, *, active=None, queue=None, history=None):
        self._snap = {"active": active, "queue": queue or [], "history": history or []}
        self.submitted: list[tuple[str, bool]] = []

    def snapshot(self):
        return self._snap

    def submit(self, key, refresh=False):
        self.submitted.append((key, refresh))
        return type("R", (), {"id": "r1", "key": key})()


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    # Keep config/state file IO inside a per-test tmp dir. profile_paths resolves
    # PROFILES_DIR/ROOT at import time, so redirect the path helpers the
    # scheduler uses rather than relying on BAKLOG_DATA_DIR.
    monkeypatch.setattr(sched, "get_active_profile_id", lambda: "testprof")
    monkeypatch.setattr(
        sched, "runs_dir", lambda *, profile_id=None: tmp_path / "runs"
    )
    monkeypatch.setattr(
        sched, "personal_dir", lambda *, profile_id=None: tmp_path / "data"
    )
    monkeypatch.setattr(sched, "_alerts_enabled", lambda _pid: False)
    monkeypatch.setattr(sched, "_scan_alerts", lambda _pid: None)
    # These scheduling tests use synthetic connected stores; connection detection
    # against the real manifest is covered in test_scheduler_connections.py.
    monkeypatch.setattr(sched, "_profile_connected", lambda _key, _pid: True)


def _make(manager, *, is_pro=True, missing=lambda reqs: list(reqs)):
    return sched.BackgroundScheduler(
        manager=manager,
        fetchers=FETCHERS,
        missing_requirements=missing,
        is_pro_fn=lambda: is_pro,
    )


def _set_ages(monkeypatch, ages, default=0.0):
    # Unlisted stores default to "fresh" so only explicitly-listed stores are
    # candidates. A key mapped to None means "never fetched" (treated as stale).
    monkeypatch.setattr(
        sched, "_catalog_age_sec", lambda mk, pid, now: ages.get(mk, default)
    )


def test_skips_when_not_pro(monkeypatch):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 1})
    mgr = FakeManager()
    assert _make(mgr, is_pro=False).tick(now=time.time()) is None
    assert mgr.submitted == []


def test_enqueues_stalest_store_with_refresh(monkeypatch):
    # steam is past 24h and supports refresh; gog is fresh.
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100, "gog": 10})
    mgr = FakeManager()
    key = _make(mgr).tick(now=time.time())
    assert key == "steam"
    assert mgr.submitted == [("steam", True)]


def test_picks_stalest_and_uses_full_fetch_without_refreshargs(monkeypatch):
    # gog is older than steam and has no refreshArgs -> submit(refresh=False).
    _set_ages(
        monkeypatch,
        {
            "steam": sched.DEFAULT_STALE_AGE_SEC + 10,
            "gog": sched.DEFAULT_STALE_AGE_SEC + 9999,
        },
    )
    mgr = FakeManager()
    key = _make(mgr).tick(now=time.time())
    assert key == "gog"
    assert mgr.submitted == [("gog", False)]


def test_never_fetched_counts_as_stale(monkeypatch):
    _set_ages(monkeypatch, {"steam": None, "gog": 10})  # steam never fetched
    mgr = FakeManager()
    assert _make(mgr).tick(now=time.time()) == "steam"


def test_skips_when_in_flight(monkeypatch):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    mgr = FakeManager(active={"key": "gog", "status": "running"})
    assert _make(mgr).tick(now=time.time()) is None
    assert mgr.submitted == []


def test_skips_when_queue_nonempty(monkeypatch):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    mgr = FakeManager(queue=[{"key": "gog"}])
    assert _make(mgr).tick(now=time.time()) is None


def test_respects_stagger_window(monkeypatch):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    mgr = FakeManager()
    s = _make(mgr)
    now = time.time()
    assert s.tick(now=now) == "steam"
    # A second pass inside the stagger window must not enqueue again.
    assert s.tick(now=now + 60) is None
    assert mgr.submitted == [("steam", True)]


def test_skips_fetchers_with_missing_credentials(monkeypatch):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    fetchers = {
        "steam": {
            "group": "library",
            "metaKey": "steam",
            "requires": [{"env": "STEAM_API_KEY"}],
            "platforms": [],
            "refreshArgs": ["--refresh"],
        },
    }
    mgr = FakeManager()
    s = sched.BackgroundScheduler(
        manager=mgr,
        fetchers=fetchers,
        missing_requirements=lambda reqs: ["STEAM_API_KEY"] if reqs else [],
        is_pro_fn=lambda: True,
    )
    assert s.tick(now=time.time()) is None
    assert mgr.submitted == []


def test_skips_fetcher_on_auth_cooldown(monkeypatch):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    now = time.time()
    history = [{"key": "steam", "failure_kind": "auth", "ended_at": now - 60}]
    mgr = FakeManager(history=history)
    assert _make(mgr).tick(now=now) is None
    assert mgr.submitted == []


def test_skips_auto_fetch_disabled_launcher(monkeypatch):
    # A local launcher (autoFetch:false) is the stalest store but must never be
    # enqueued by the background scheduler; the fresh web store is not stale.
    monkeypatch.setattr(
        sched,
        "_catalog_age_sec",
        lambda mk, pid, now: {
            "amazon": sched.DEFAULT_STALE_AGE_SEC + 9999,
            "steam": 10,
        }.get(mk, 10),
    )
    fetchers = {
        "steam": {"group": "library", "metaKey": "steam", "requires": [], "platforms": []},
        "amazon": {
            "group": "library",
            "metaKey": "amazon",
            "requires": [],
            "platforms": [],
            "autoFetch": False,
        },
    }
    mgr = FakeManager()
    s = sched.BackgroundScheduler(
        manager=mgr,
        fetchers=fetchers,
        missing_requirements=lambda reqs: list(reqs),
        is_pro_fn=lambda: True,
    )
    assert s.tick(now=time.time()) is None
    assert mgr.submitted == []


def test_enrichers_and_prices_never_eligible(monkeypatch):
    _set_ages(
        monkeypatch,
        {"hltb": sched.DEFAULT_STALE_AGE_SEC + 100, "itad": sched.DEFAULT_STALE_AGE_SEC + 100},
    )
    mgr = FakeManager()
    assert _make(mgr).tick(now=time.time()) is None


def test_probe_runs_when_due_and_pro(monkeypatch):
    _set_ages(monkeypatch, {"steam": 10})  # fresh — no fetch enqueued
    mgr = FakeManager()
    s = _make(mgr)
    now = time.time()
    with patch("auth.connection_probe.probe_due", return_value=True) as due:
        with patch("auth.connection_probe.run_connection_probe") as probe:
            assert s.tick(now=now) is None
    due.assert_called_once()
    probe.assert_called_once()
    assert mgr.submitted == []


def test_probe_skipped_when_not_due(monkeypatch):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    mgr = FakeManager()
    with patch("auth.connection_probe.probe_due", return_value=False):
        with patch("auth.connection_probe.run_connection_probe") as probe:
            _make(mgr).tick(now=time.time())
    probe.assert_not_called()


def test_probe_skipped_when_not_pro(monkeypatch):
    mgr = FakeManager()
    with patch("auth.connection_probe.run_connection_probe") as probe:
        _make(mgr, is_pro=False).tick(now=time.time())
    probe.assert_not_called()


def _alerts_on(monkeypatch, ages):
    monkeypatch.setattr(sched, "_alerts_enabled", lambda _pid: True)
    monkeypatch.setattr(sched, "_file_age_sec", lambda fn, pid, now: ages.get(fn, 0.0))


STALE_ALERT = sched.DEFAULT_ALERT_STALE_SEC + 1


def test_alert_sources_enqueued_when_opted_in_and_stale(monkeypatch):
    _set_ages(monkeypatch, {"steam": 10})
    _alerts_on(monkeypatch, {"itad_prices.json": STALE_ALERT, "free_claims.json": STALE_ALERT + 50})
    mgr = FakeManager()
    assert _make(mgr).tick(now=time.time()) == "claims"
    assert mgr.submitted == [("claims", False)]


def test_alert_sources_never_enqueued_when_opt_in_off(monkeypatch):
    _set_ages(monkeypatch, {"steam": 10})
    monkeypatch.setattr(sched, "_file_age_sec", lambda fn, pid, now: STALE_ALERT)
    mgr = FakeManager()
    assert _make(mgr).tick(now=time.time()) is None
    assert mgr.submitted == []


def test_alert_sources_skip_when_fresh(monkeypatch):
    _set_ages(monkeypatch, {"steam": 10})
    _alerts_on(monkeypatch, {"itad_prices.json": 60.0, "free_claims.json": 60.0})
    mgr = FakeManager()
    assert _make(mgr).tick(now=time.time()) is None


def test_library_refresh_wins_over_alert_sources(monkeypatch):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    _alerts_on(monkeypatch, {"itad_prices.json": None, "free_claims.json": None})
    mgr = FakeManager()
    assert _make(mgr).tick(now=time.time()) == "steam"
    assert mgr.submitted == [("steam", True)]


def test_alert_stagger_is_independent_of_library(monkeypatch):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    _alerts_on(monkeypatch, {"itad_prices.json": STALE_ALERT})
    mgr = FakeManager()
    s = _make(mgr)
    now = time.time()
    assert s.tick(now=now) == "steam"
    assert s.tick(now=now + 60) == "itad"
    assert s.tick(now=now + 120) is None
    assert mgr.submitted == [("steam", True), ("itad", False)]


def test_alert_sources_respect_quiet_hours(monkeypatch):
    _set_ages(monkeypatch, {"steam": 10})
    _alerts_on(monkeypatch, {"itad_prices.json": STALE_ALERT})
    monkeypatch.setattr(sched.BackgroundScheduler, "_in_quiet_hours", staticmethod(lambda cfg, now: True))
    mgr = FakeManager()
    assert _make(mgr).tick(now=time.time()) is None
    assert mgr.submitted == []


def test_alert_sources_skip_missing_itad_key(monkeypatch):
    _set_ages(monkeypatch, {"steam": 10})
    _alerts_on(monkeypatch, {"itad_prices.json": STALE_ALERT})
    fetchers = {**FETCHERS, "itad": {**FETCHERS["itad"], "requires": [{"env": "ITAD_API_KEY"}]}}
    mgr = FakeManager()
    s = sched.BackgroundScheduler(
        manager=mgr,
        fetchers=fetchers,
        missing_requirements=lambda reqs: list(reqs),
        is_pro_fn=lambda: True,
    )
    assert s.tick(now=time.time()) is None


def test_alert_stale_hours_config(monkeypatch, tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "scheduler.json").write_text('{"alert_stale_hours": 1}', encoding="utf-8")
    _set_ages(monkeypatch, {"steam": 10})
    _alerts_on(monkeypatch, {"itad_prices.json": 3601.0})
    mgr = FakeManager()
    assert _make(mgr).tick(now=time.time()) == "itad"


def test_scan_backstop_runs_each_pro_tick(monkeypatch):
    scans: list[str] = []
    monkeypatch.setattr(sched, "_scan_alerts", scans.append)
    _set_ages(monkeypatch, {"steam": 10})
    _make(FakeManager()).tick(now=time.time())
    _make(FakeManager(), is_pro=False).tick(now=time.time())
    assert scans == ["testprof"]


def test_scan_backstop_errors_are_swallowed(monkeypatch):
    def boom(_pid):
        raise RuntimeError("nope")

    monkeypatch.setattr(sched, "_scan_alerts", boom)
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    assert _make(FakeManager()).tick(now=time.time()) == "steam"


def test_state_file_keeps_both_clocks(monkeypatch, tmp_path):
    _set_ages(monkeypatch, {"steam": sched.DEFAULT_STALE_AGE_SEC + 100})
    _alerts_on(monkeypatch, {"itad_prices.json": STALE_ALERT})
    s = _make(FakeManager())
    now = time.time()
    s.tick(now=now)
    s.tick(now=now + 60)
    doc = json.loads((tmp_path / "runs" / "scheduler_state.json").read_text(encoding="utf-8"))
    attempts = doc.pop("attempts")
    assert attempts["steam"]["at"] == now
    assert attempts["itad"]["at"] == now + 60
    assert doc == {"last_run": now, "last_alert_run": now + 60, "last_alert_attempt:itad": now + 60}


def test_alert_source_that_writes_nothing_does_not_starve_the_other(monkeypatch):
    # fetch_itad exits 0 without writing when the wishlist is empty, so its file stays missing.
    _set_ages(monkeypatch, {"steam": 10})
    _alerts_on(monkeypatch, {"itad_prices.json": None, "free_claims.json": STALE_ALERT})
    mgr = FakeManager()
    s = _make(mgr)
    now = time.time()
    assert s.tick(now=now) == "itad"
    later = now + sched.DEFAULT_STAGGER_SEC + 1
    assert s.tick(now=later) == "claims"
    assert s.tick(now=later + sched.DEFAULT_STAGGER_SEC + 1) is None
    assert [k for k, _ in mgr.submitted] == ["itad", "claims"]


def test_stale_wishlist_can_enqueue_with_price_overlay(monkeypatch):
    fetchers = {
        "steam": {**FETCHERS["steam"]},
        "wishlistGog": {
            "group": "wishlist",
            "metaKey": "wishlistGog",
            "requires": [],
            "platforms": [],
            "refreshArgs": ["--refresh"],
        },
    }
    monkeypatch.setattr(
        sched,
        "_refresh_catalog_age_sec",
        lambda key, spec, pid, now: {
            "steam": 10,
            "wishlistGog": sched.DEFAULT_STALE_AGE_SEC + 50,
        }.get(key, 10),
    )
    mgr = FakeManager()
    s = sched.BackgroundScheduler(
        manager=mgr,
        fetchers=fetchers,
        missing_requirements=lambda reqs: [],
        is_pro_fn=lambda: True,
    )
    assert s.tick(now=time.time()) == "wishlistGog"
    assert mgr.submitted == [("wishlistGog", False)]


def test_paused_humble_wishlist_is_skipped(monkeypatch):
    fetchers = {
        "wishlistHumble": {
            "group": "wishlist",
            "metaKey": "wishlistHumble",
            "requires": [],
            "platforms": [],
            "refreshArgs": ["--refresh"],
            "pausedReason": "Humble has wishlist offline",
        },
        "steam": {**FETCHERS["steam"]},
    }
    monkeypatch.setattr(
        sched,
        "_refresh_catalog_age_sec",
        lambda key, spec, pid, now: sched.DEFAULT_STALE_AGE_SEC + 100,
    )
    mgr = FakeManager()
    s = sched.BackgroundScheduler(
        manager=mgr,
        fetchers=fetchers,
        missing_requirements=lambda reqs: [],
        is_pro_fn=lambda: True,
    )
    assert s.tick(now=time.time()) == "steam"


def test_wishlist_age_uses_real_catalog_filename(monkeypatch, tmp_path):
    ages = {}

    def fake_file_age(filename, profile_id, now):
        ages[filename] = True
        if filename == "games_wishlist_gog.json":
            return sched.DEFAULT_STALE_AGE_SEC + 10
        return 10

    monkeypatch.setattr(sched, "_file_age_sec", fake_file_age)
    monkeypatch.setattr(sched, "_catalog_age_sec", lambda mk, pid, now: 10)
    spec = {"group": "wishlist", "metaKey": "wishlistGog"}
    age = sched._refresh_catalog_age_sec("wishlistGog", spec, "testprof", time.time())
    assert age == sched.DEFAULT_STALE_AGE_SEC + 10
    assert "games_wishlist_gog.json" in ages
    assert "games_wishlistGog.json" not in ages


def test_library_still_wins_over_stale_wishlist(monkeypatch):
    fetchers = {
        "steam": {**FETCHERS["steam"]},
        "wishlistGog": {
            "group": "wishlist",
            "metaKey": "wishlistGog",
            "requires": [],
            "platforms": [],
            "refreshArgs": ["--refresh"],
        },
    }
    monkeypatch.setattr(
        sched,
        "_refresh_catalog_age_sec",
        lambda key, spec, pid, now: {
            "steam": sched.DEFAULT_STALE_AGE_SEC + 200,
            "wishlistGog": sched.DEFAULT_STALE_AGE_SEC + 50,
        }.get(key, 10),
    )
    mgr = FakeManager()
    s = sched.BackgroundScheduler(
        manager=mgr,
        fetchers=fetchers,
        missing_requirements=lambda reqs: [],
        is_pro_fn=lambda: True,
    )
    assert s.tick(now=time.time()) == "steam"


def test_alert_clock_can_refresh_stale_console_wishlist(monkeypatch):
    fetchers = {
        **FETCHERS,
        "wishlistPsn": {
            "group": "wishlist",
            "metaKey": "wishlistPsn",
            "requires": [],
            "platforms": [],
            "refreshArgs": ["--refresh"],
        },
    }
    _set_ages(monkeypatch, {"steam": 10})
    _alerts_on(
        monkeypatch,
        {
            "itad_prices.json": 60.0,
            "free_claims.json": 60.0,
            "games_wishlist_psn.json": STALE_ALERT,
            "games_wishlist_xbox.json": 60.0,
            "games_wishlist_nintendo.json": 60.0,
        },
    )
    mgr = FakeManager()
    s = sched.BackgroundScheduler(
        manager=mgr,
        fetchers=fetchers,
        missing_requirements=lambda reqs: [],
        is_pro_fn=lambda: True,
    )
    assert s.tick(now=time.time()) == "wishlistPsn"
    assert mgr.submitted == [("wishlistPsn", False)]


def test_stale_wishlist_uses_only_new_overlay_not_full_refresh(monkeypatch):
    fetchers = {
        **FETCHERS,
        "wishlistGog": {
            "group": "wishlist",
            "metaKey": "wishlistGog",
            "requires": [],
            "platforms": [],
            "refreshArgs": ["--refresh"],
        },
    }
    monkeypatch.setattr(
        sched,
        "_refresh_catalog_age_sec",
        lambda key, spec, pid, now: {
            "steam": 10,
            "gog": 10,
            "wishlistGog": sched.DEFAULT_STALE_AGE_SEC + 40,
        }.get(key, 10),
    )
    mgr = FakeManager()
    s = sched.BackgroundScheduler(
        manager=mgr,
        fetchers=fetchers,
        missing_requirements=lambda reqs: [],
        is_pro_fn=lambda: True,
    )
    assert s.tick(now=time.time()) == "wishlistGog"
    assert mgr.submitted == [("wishlistGog", False)]


def test_probe_skipped_when_scheduler_disabled(monkeypatch):
    mgr = FakeManager()
    s = _make(mgr)
    monkeypatch.setattr(
        s,
        "_load_config",
        lambda _pid: {
            "enabled": False,
            "stale_age_sec": sched.DEFAULT_STALE_AGE_SEC,
            "stagger_sec": sched.DEFAULT_STAGGER_SEC,
            "probe_interval_sec": sched.DEFAULT_PROBE_INTERVAL_SEC,
            "alert_stale_sec": sched.DEFAULT_ALERT_STALE_SEC,
            "quiet_start_hour": None,
            "quiet_end_hour": None,
        },
    )
    with patch("auth.connection_probe.run_connection_probe") as probe:
        s.tick(now=time.time())
    probe.assert_not_called()
