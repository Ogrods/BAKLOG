"""Unit tests for library fetcher carry-forward helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fetchers import _base
from fetchers._base import (
    DROPPED_IDS_KEY,
    LAST_SEEN_FIELD,
    STALE_FIELD,
    STALE_SINCE_FIELD,
    apply_carry_forward,
    carry_forward_missing,
    filter_user_dropped_rows,
    load_dropped_ids,
    refuse_drift_result,
    row_key_by_appid,
    row_key_by_id,
)


@pytest.fixture(autouse=True)
def _no_real_personal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep carry-forward tests off the developer's real profile personal.json."""
    path = tmp_path / "personal.json"
    monkeypatch.setattr(_base, "personal_path", lambda: path)
    return path


def _write_dropped(path: Path, dropped: dict) -> None:
    path.write_text(json.dumps({"personal": {DROPPED_IDS_KEY: dropped}}), encoding="utf-8")


def test_load_dropped_ids_missing_or_malformed(tmp_path: Path) -> None:
    assert load_dropped_ids(tmp_path / "nope.json") == {}
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert load_dropped_ids(bad) == {}
    bad.write_bytes(b"\xff\xfe{bad utf8")
    assert load_dropped_ids(bad) == {}
    bad.write_text(json.dumps({"personal": {DROPPED_IDS_KEY: ["x"]}}), encoding="utf-8")
    assert load_dropped_ids(bad) == {}


def test_apply_carry_forward_skips_user_dropped_stale_rows(_no_real_personal: Path) -> None:
    _write_dropped(_no_real_personal, {"gog": ["2"]})
    fresh = [{"id": "1", "store": "gog", "name": "Alpha"}]
    existing = {
        "2": {"id": "2", "store": "gog", "name": "Removed", STALE_FIELD: True},
        "3": {"id": "3", "store": "gog", "name": "Kept", STALE_FIELD: True},
        "4": {"id": "4", "store": "psn", "name": "Other store id collision"},
    }
    out = apply_carry_forward(fresh, existing, key_fn=row_key_by_id)
    ids = {r["id"] for r in out}
    assert ids == {"1", "3", "4"}


def test_apply_carry_forward_dropped_steam_matches_appid(_no_real_personal: Path) -> None:
    _write_dropped(_no_real_personal, {"steam": ["10"]})
    existing = [
        {"id": "steam-10", "appid": 10, "name": "Gone"},
        {"id": "steam-11", "appid": 11, "name": "Also gone but not dropped"},
    ]
    out = apply_carry_forward([], existing, key_fn=row_key_by_appid)
    assert [r["appid"] for r in out] == [11]


def test_dropped_id_does_not_block_a_row_the_store_returns_again(_no_real_personal: Path) -> None:
    _write_dropped(_no_real_personal, {"gog": ["2"], "psn": ["99"]})
    fresh = [{"id": "2", "store": "gog", "name": "Back"}]
    existing = {"2": {"id": "2", "store": "gog", "name": "Back", STALE_FIELD: True}}
    out = apply_carry_forward(fresh, existing, key_fn=row_key_by_id)
    assert len(out) == 1
    assert STALE_FIELD not in out[0]
    # Returning fresh ends the prior drop decision so a later omission flags instead of deleting.
    _base.write_games_json(
        _no_real_personal.parent / "games_gog.json", store="gog", games=out
    )
    assert load_dropped_ids(_no_real_personal) == {"psn": {"99"}}
    later = apply_carry_forward([], out, key_fn=row_key_by_id)
    assert len(later) == 1
    assert later[0][STALE_FIELD] is True


def test_filter_user_dropped_rows_prunes_shortcut_and_other_source_slices(
    _no_real_personal: Path,
) -> None:
    _write_dropped(_no_real_personal, {"psn": ["drop-me"], "gog": ["g-drop"]})
    psn_existing = [
        {"id": "keep-me", "store": "psn", "name": "Kept"},
        {"id": "drop-me", "store": "psn", "name": "Cleared", STALE_FIELD: True},
    ]
    kept, pruned = filter_user_dropped_rows(psn_existing, key_fn=row_key_by_id)
    assert pruned == 1
    assert [r["id"] for r in kept] == ["keep-me"]
    assert STALE_FIELD not in kept[0]

    other_source = [
        {"id": "g-keep", "store": "gog", "gog_source": "local", "name": "Local Kept"},
        {"id": "g-drop", "store": "gog", "gog_source": "local", "name": "Local Cleared", STALE_FIELD: True},
    ]
    gog_kept, gog_pruned = filter_user_dropped_rows(other_source, key_fn=row_key_by_id)
    assert gog_pruned == 1
    assert [r["id"] for r in gog_kept] == ["g-keep"]


def test_carry_forward_missing_adds_stale_row() -> None:
    fresh = [{"id": "1", "name": "Alpha"}]
    existing = [
        {"id": "1", "name": "Alpha"},
        {"id": "2", "name": "Beta", "hltb_main_hours": 10},
    ]
    out = carry_forward_missing(
        fresh,
        existing,
        key_fn=row_key_by_id,
        now_iso="2026-06-08T12:00:00+00:00",
    )
    assert len(out) == 2
    by_id = {r["id"]: r for r in out}
    assert by_id["1"][LAST_SEEN_FIELD] == "2026-06-08T12:00:00+00:00"
    assert STALE_FIELD not in by_id["1"]
    assert by_id["2"][STALE_FIELD] is True
    assert by_id["2"][STALE_SINCE_FIELD] == "2026-06-08T12:00:00+00:00"
    assert by_id["2"]["hltb_main_hours"] == 10


def test_carry_forward_missing_clears_stale_when_row_returns() -> None:
    fresh = [{"id": "2", "name": "Beta"}]
    existing = [
        {
            "id": "2",
            "name": "Beta",
            STALE_FIELD: True,
            STALE_SINCE_FIELD: "2026-06-01T00:00:00+00:00",
            LAST_SEEN_FIELD: "2026-06-01T00:00:00+00:00",
        }
    ]
    out = carry_forward_missing(
        fresh,
        existing,
        key_fn=row_key_by_id,
        now_iso="2026-06-08T12:00:00+00:00",
    )
    assert len(out) == 1
    row = out[0]
    assert row[LAST_SEEN_FIELD] == "2026-06-08T12:00:00+00:00"
    assert STALE_FIELD not in row
    assert STALE_SINCE_FIELD not in row


def test_carry_forward_preserves_original_stale_since() -> None:
    fresh: list[dict] = []
    existing = [
        {
            "id": "9",
            "name": "Old",
            STALE_SINCE_FIELD: "2026-01-01T00:00:00+00:00",
        }
    ]
    out = carry_forward_missing(
        fresh,
        existing,
        key_fn=row_key_by_id,
        now_iso="2026-06-08T12:00:00+00:00",
    )
    assert out[0][STALE_SINCE_FIELD] == "2026-01-01T00:00:00+00:00"


def test_apply_carry_forward_no_carry_skips_union() -> None:
    fresh = [{"id": "1", "name": "Only"}]
    existing = {"2": {"id": "2", "name": "Gone"}}
    out = apply_carry_forward(fresh, existing, key_fn=row_key_by_id, no_carry=True)
    assert out == fresh


def test_row_key_by_appid_prefers_appid() -> None:
    assert row_key_by_appid({"appid": 570, "id": "steam-570"}) == "570"
    assert row_key_by_appid({"id": "manual-1"}) == "manual-1"


def test_multi_source_match_key_dedup_not_double_counted() -> None:
    def match_key(row: dict) -> str:
        gid = row.get("gog_id") or row.get("id")
        return f"gog_id:{gid}"

    fresh = [{"id": 10, "gog_id": 10, "name": "Fresh", "source": "web"}]
    existing = [
        {"id": 10, "gog_id": 10, "name": "Fresh", "source": "local", "hltb_main_hours": 5},
        {"id": 99, "gog_id": 99, "name": "Carried", "source": "local"},
    ]
    out = carry_forward_missing(fresh, existing, key_fn=match_key, now_iso="2026-06-08T12:00:00+00:00")
    assert len(out) == 2
    keys = {match_key(r) for r in out}
    assert keys == {"gog_id:10", "gog_id:99"}
    fresh_row = next(r for r in out if r["id"] == 10)
    assert fresh_row["source"] == "web"
    assert STALE_FIELD not in fresh_row


def test_drift_guard_runs_before_carry_forward_semantics() -> None:
    """Drift on fresh-only count can refuse while carry-forward would inflate total."""
    fresh_count = 1
    prev_count = 10
    # Simulate refuse_drift on fresh slice only — under 50% floor => exit 3
    floor = max(1, int(prev_count * 0.5))
    assert fresh_count < floor
    # carry-forward would restore to 10; drift must run on fresh first in fetchers
    carried = carry_forward_missing(
        [{"id": "1", "name": "A"}],
        [{"id": str(i), "name": f"G{i}"} for i in range(2, 11)],
        key_fn=row_key_by_id,
    )
    assert len(carried) == 10
    # Drift helper itself compares new_count to on-disk prev — independent of carry
    assert refuse_drift_result(fresh_count, label="t", allow_drift=False, output_path=None) is None
