"""Retained rows from a store's other source must respect user removals."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from fetchers import _base

SOURCES = {
    "gog": ("local", "web"),
    "amazon": ("launcher", "web"),
    "itch": ("local", "api"),
}


@pytest.fixture(params=list(SOURCES))
def sync(request, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    store = request.param
    mod = importlib.import_module(f"fetchers.fetch_{store}")
    current, other = SOURCES[store]
    catalog = tmp_path / f"games_{store}.json"
    personal = tmp_path / "personal.json"

    def make(i, source, **kw):
        ident = str(i) if store == "amazon" else i
        r = {
            "store": store,
            "id": ident,
            "name": f"Distinct Adventure {i}",
            "source": source,
            "type": "game",
            "tags": [],
        }
        if store == "gog":
            r["gog_id"] = i
        elif store == "amazon":
            r["asin"] = f"ASIN{i}"
        else:
            r["itch_id"] = i
            r["classification"] = "game"
        r.update(kw)
        return r

    rows = [
        make(1, current),
        make(2, other, stale=True, stale_since="2026-01-01T00:00:00+00:00"),
        make(3, other),
    ]
    catalog.write_text(json.dumps({"store": store, "games": rows}), encoding="utf-8")

    def set_dropped(ids):
        personal.write_text(
            json.dumps({"personal": {_base.DROPPED_IDS_KEY: {store: [str(i) for i in ids]}}}),
            encoding="utf-8",
        )

    def dropped():
        return json.loads(personal.read_text(encoding="utf-8"))["personal"][_base.DROPPED_IDS_KEY].get(store, [])

    set_dropped([])
    monkeypatch.setattr(_base, "personal_path", lambda: personal)
    monkeypatch.setattr(_base, "resolve_catalog_path", lambda p: catalog)
    monkeypatch.setattr(mod, "catalog_file", lambda p: catalog)
    monkeypatch.setattr(mod, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(mod, "resolve_source", lambda *a, **k: current)
    monkeypatch.setattr(mod, "HltbClient", MagicMock())
    if hasattr(mod, "mark_connected"):
        monkeypatch.setattr(mod, "mark_connected", lambda *a, **k: None)
    monkeypatch.setattr(sys, "platform", "win32")
    args = [f"fetch_{store}", "--source", current, "--skip-hltb", "--allow-drift"]
    monkeypatch.setattr(sys, "argv", args)

    hooks = {"during": lambda: None, "before_write": lambda: None}

    def load(*a, **k):
        hooks["during"]()
        if store == "gog":
            return [{"gog_id": 1, "name": "Distinct Adventure 1"}]
        if store == "amazon":
            return [{"amazon_product_id": "1", "name": "Distinct Adventure 1", "asin": "ASIN1"}]
        return [{"itch_id": 1, "name": "Distinct Adventure 1", "classification": "game"}]

    monkeypatch.setattr(
        mod, "_load_launcher_records" if store == "amazon" else "_load_local_records", load
    )
    if store == "amazon":
        monkeypatch.setattr(mod, "run_with_heartbeat", lambda fn, *a, **k: fn())

    original = mod.apply_carry_forward

    def carry(*a, **k):
        out = original(*a, **k)
        hooks["before_write"]()
        return out

    monkeypatch.setattr(mod, "apply_carry_forward", carry)

    def run():
        assert mod.main() == 0
        return {str(g["id"]): g for g in json.loads(catalog.read_text(encoding="utf-8"))["games"]}

    return {
        "run": run,
        "hooks": hooks,
        "set": set_dropped,
        "dropped": dropped,
        "args": args,
        "store": store,
    }


@pytest.mark.parametrize("when", ["during", "before_write"])
def test_clear_during_sync_removes_retained_other_source_row(sync, when) -> None:
    sync["hooks"][when] = lambda: sync["set"](["2"])
    games = sync["run"]()
    assert set(games) == {"1", "3"}
    assert sync["dropped"]() == ["2"]


def test_retained_other_source_rows_keep_missing_state(sync) -> None:
    games = sync["run"]()
    assert set(games) == {"1", "2", "3"}
    assert games["2"].get("stale") is True
    assert games["2"]["stale_since"] == "2026-01-01T00:00:00+00:00"
    assert not games["3"].get("stale")
    assert not games["1"].get("stale")


def test_fresh_return_still_expires_removal(sync) -> None:
    sync["set"](["1"])
    games = sync["run"]()
    assert "1" in games
    assert sync["dropped"]() == []


def test_no_carry_respects_clear_of_retained_row(sync) -> None:
    sync["args"].append("--no-carry")
    sync["hooks"]["during"] = lambda: sync["set"](["2"])
    games = sync["run"]()
    assert set(games) == {"1", "3"}
    assert sync["dropped"]() == ["2"]
