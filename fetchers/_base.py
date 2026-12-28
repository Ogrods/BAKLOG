"""Common helpers for per-store fetch scripts."""

from __future__ import annotations

import argparse
import json
import sys
import threading
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from clients.steam_metadata import (
    FILL_IF_MISSING_FIELDS,
    LEGACY_STORE_FIELDS_FIELD,
    STEAM_FILLED_FIELDS_FIELD,
    STEAM_TAGS_APPID_FIELD,
    drop_steam_fill_provenance,
    record_legacy_store_fields,
)
from shared import catalog_sync
from shared.json_util import dumps_games_json
from shared.personal_lock import personal_file_lock
from shared.profile_paths import personal_path, resolve_catalog_path
from shared.safe_write import safe_write_text

STEAM_CREDENTIALS_HINT = (
    "Steam is not connected for this profile. "
    "Open Connections → Steam → Connect (sign in to capture your API key and SteamID)."
)

STEAM_PRIVATE_PROFILE_HINT = (
    "Steam returned 0 games — set Steam Profile → Privacy → Game details to Public, then retry."
)


def catalog_file(path: Path) -> Path:
    """Resolved on-disk path for a catalog JSON under the active profile."""
    return catalog_sync.tracked(resolve_catalog_path(path))


def _final_dual_source_rows(
    pending: dict[str, Any], rows: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], bool]:
    dropped = load_dropped_ids(pending["path"])
    if not dropped:
        return rows, False
    key_fn = pending["key_fn"]
    fresh = {key_fn(r) for r in pending["fresh"]}
    kept = [
        r
        for r in rows
        if not isinstance(r, dict)
        or key_fn(r) in fresh
        or not _is_dropped(r, dropped, key_fn(r))
    ]
    return kept, len(kept) != len(rows)


def _restore_undone_rows(
    pending: dict[str, Any], rows: list[Any], disk: Path
) -> list[Any]:
    pruned = pending.get("pruned") or []
    if not pruned:
        return rows
    dropped = load_dropped_ids(pending["path"])
    key_fn = pending["key_fn"]
    present = {key_fn(r) for r in rows if isinstance(r, dict)}
    fresh = {key_fn(r) for r in pending["fresh"]}
    restored = list(rows)
    for row in pruned:
        key = key_fn(row)
        if key in present or key in fresh or _is_dropped(row, dropped, key):
            continue
        restored.append(catalog_sync.restore_catalog_row(disk, dict(row)))
        present.add(key)
    return restored if len(restored) != len(rows) else rows


def discard_pending_pruned_rows(predicate: Callable[[dict[str, Any]], bool]) -> None:
    """Exclude pruned rows that a store-specific pass would also discard."""
    pending = _pending()
    if pending is not None:
        pending["pruned"] = [r for r in pending.get("pruned", []) if not predicate(r)]


def pending_personal_lock():
    """Lock personal data before a caller acquires another commit lock."""
    pending = _pending()
    target = pending["path"] if pending is not None else personal_path()
    return personal_file_lock(target, create=False)


def _commit_pending_expiration(pending: dict[str, Any], rows: list[Any] | None) -> None:
    _pending_local.value = None
    key_fn = pending["key_fn"]
    fresh = pending["fresh"]
    if rows is not None:
        written = {key_fn(r) for r in rows if isinstance(r, dict)}
        fresh = [r for r in fresh if key_fn(r) in written]
    dropped = load_dropped_ids(pending["path"])
    if dropped and any(_is_dropped(r, dropped, key_fn(r)) for r in fresh):
        _expire_returned_dropped_ids(fresh, key_fn=key_fn, path=pending["path"])


def _parse_catalog(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None
    if isinstance(data, dict) and isinstance(data.get("games"), list):
        return data
    return None


def _write_with_pending(disk: Path, text: str) -> None:
    pending = _pending()
    if pending is None or _parse_catalog(text) is None:
        catalog_sync.write_merged(disk, text, lambda p, t: safe_write_text(p, t))
        return
    target = pending["path"]
    # No personal file means there is nothing to expire; still create the lock
    # only when the profile already has personal data.
    guard = personal_file_lock(target) if target.exists() else nullcontext()
    with guard:
        final_rows: list[Any] | None = None

        def transform(merged_text: str) -> str:
            nonlocal final_rows
            data = _parse_catalog(merged_text)
            if data is None:
                return merged_text
            rows = data["games"]
            if pending["dual"] or pending.get("pruned"):
                kept = rows
                changed = False
                if pending["dual"]:
                    kept, changed = _final_dual_source_rows(pending, rows)
                restored = _restore_undone_rows(pending, kept, disk)
                changed = changed or len(restored) != len(kept)
                kept = restored
                if changed:
                    rows = kept
                    data["games"] = kept
                    if "game_count" in data:
                        if data.get("store") == "gog":
                            from shared.library_noise import catalog_game_count

                            data["game_count"] = catalog_game_count(kept)
                        else:
                            data["game_count"] = len(kept)
                    if pending.get("compact"):
                        merged_text = dumps_games_json(data)
                    else:
                        merged_text = json.dumps(data, indent=2, ensure_ascii=False)
            final_rows = rows
            return merged_text

        catalog_sync.write_merged(
            disk, text, lambda p, t: safe_write_text(p, t), transform=transform
        )
        _commit_pending_expiration(pending, final_rows)


def write_catalog_text(path: Path, text: str) -> Path:
    """Atomic write + rotated backup for a games_*.json / itad catalog file."""
    disk = resolve_catalog_path(path)
    _write_with_pending(disk, text)
    return disk


def configure_stdout() -> None:
    """UTF-8 + line-buffered stdout/stderr for fetcher children.

    ``line_buffering=True`` is essential, not cosmetic: the server captures a
    fetcher via ``stdout=PIPE`` and kills it if it sees no output for 180s. On a
    pipe, Python defaults to block buffering (and ``reconfigure`` overrides
    ``PYTHONUNBUFFERED``), so during a slow run - e.g. a cold cache where Steam's
    1.5s store throttle applies to every game - the per-game progress lines pile
    up in the buffer and never reach the server, which then false-kills a healthy
    fetch as "no output for 60s". Flushing on every newline keeps progress
    visible so the stall watchdog only fires on a genuinely wedged child.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, OSError):
            pass


def add_only_new_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--only-new",
        action="store_true",
        help="Skip per-row enrichment for titles already in the output file",
    )


def add_refresh_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Rebuild every wishlist row, including cached titles",
    )


WISHLIST_PRICE_FIELDS = ("price", "price_initial", "discount_percent", "currency")
# Time when a refresh first retained a price the store did not return.
PRICE_UNVERIFIED_FIELD = "price_unverified_since"
WISHLIST_FX_FIELDS = (
    "price_amount",
    "price_amount_initial",
    "currency_native",
    "price_native",
    "price_initial_native",
    "fx_converted",
    "fx_price_parser",
)


_UNUSABLE_WISHLIST_PRICE_SENTINELS = frozenset({
    "n/a",
    "na",
    "-",
    "--",
    "tba",
    "coming soon",
    "none",
    "null",
    "unavailable",
})


def live_wishlist_price_usable(live: dict[str, Any] | None) -> bool:
    if not isinstance(live, dict):
        return False
    price = live.get("price")
    if price is None:
        return False
    if isinstance(price, (int, float)):
        return True
    text = str(price).strip()
    if not text:
        return False
    return text.lower() not in _UNUSABLE_WISHLIST_PRICE_SENTINELS


def overlay_wishlist_prices(cached: dict[str, Any], live: dict[str, Any] | None) -> dict[str, Any]:
    """Copy live store prices onto a cached wishlist row when the live price is usable.

    Missing live prices keep the cached sale. A later successful overlay may clear
    ``discount_percent`` when the sale ended. FX snapshot fields are dropped so the
    next conversion uses the new native price.
    """
    row = dict(cached)
    if not live_wishlist_price_usable(live):
        if live_wishlist_price_usable(cached):
            row[PRICE_UNVERIFIED_FIELD] = (
                cached.get(PRICE_UNVERIFIED_FIELD) or datetime.now(UTC).isoformat()
            )
        return row
    row.pop(PRICE_UNVERIFIED_FIELD, None)
    changed = any(row.get(k) != live.get(k) for k in WISHLIST_PRICE_FIELDS)
    if not changed:
        return row
    for key in WISHLIST_PRICE_FIELDS:
        row[key] = live.get(key)
    for key in WISHLIST_FX_FIELDS:
        row.pop(key, None)
    return row


def preserve_wishlist_prices(
    fresh: dict[str, Any], cached: dict[str, Any] | None
) -> dict[str, Any]:
    """Keep the previous price, including its FX snapshot, after a failed price lookup."""
    if not cached or not live_wishlist_price_usable(cached):
        return fresh
    row = dict(fresh)
    for key in (*WISHLIST_PRICE_FIELDS, *WISHLIST_FX_FIELDS):
        if key in cached:
            row[key] = cached[key]
        else:
            row.pop(key, None)
    row[PRICE_UNVERIFIED_FIELD] = (
        cached.get(PRICE_UNVERIFIED_FIELD) or datetime.now(UTC).isoformat()
    )
    return row


def refreshed_wishlist_prices(
    fresh: dict[str, Any], cached: dict[str, Any] | None
) -> dict[str, Any]:
    if cached and not live_wishlist_price_usable(fresh):
        return preserve_wishlist_prices(fresh, cached)
    return fresh


def apply_fx_before_wishlist_write(payload: dict[str, Any]) -> dict[str, Any]:
    """Best-effort FX on a wishlist payload before it is written."""
    try:
        from shared.fx import ensure_fx_rates, load_fx_rates
        from shared.wishlist_fx import apply_fx_to_catalog_payload, display_currency_for_profile

        try:
            rates = ensure_fx_rates()
        except Exception:
            rates = load_fx_rates()
        if rates:
            apply_fx_to_catalog_payload(payload, display_currency_for_profile(), rates)
    except Exception:
        pass
    return payload


def add_hltb_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--skip-hltb", action="store_true", help="Skip HowLongToBeat lookups")
    add_only_new_arg(parser)


def add_dry_run_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print summary and skip writing the output JSON file",
    )


def add_allow_empty_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="Allow writing an empty result (e.g. genuinely empty wishlist).",
    )
    parser.add_argument(
        "--allow-drift",
        action="store_true",
        help=(
            "Allow writing a result that is sharply smaller than the previous "
            "fetch (default threshold: 50%%). Use when a store legitimately "
            "lost titles (delisted, deauthorized devices, etc.)."
        ),
    )


def add_no_carry_arg(parser: argparse.ArgumentParser) -> None:
    """Opt out of carry-forward so a fetch writes only the fresh upstream set."""
    parser.add_argument(
        "--rebuild",
        "--no-carry",
        dest="no_carry",
        action="store_true",
        help=(
            "Write only games returned by this fetch (drop carried rows that are "
            "missing from the store). CLI power-user prune; in the app, use Clear "
            "on the 'Missing from last sync' chip or Remove on a flagged row."
        ),
    )


# Row markers for games carried forward from a prior catalog when absent from
# the latest upstream fetch (windowed APIs, partial captures, etc.).
STALE_FIELD = "stale"
STALE_SINCE_FIELD = "stale_since"
LAST_SEEN_FIELD = "last_seen"

RowKeyFn = Callable[[dict[str, Any]], str]

# personal.json -> personal["__dropped_ids_v1"] = {"<store>": ["<id>", ...]}.
# Written by the dashboard when the user removes a game flagged stale; the next
# sync of that store stops carrying those rows forward (js/personal-storage.js
# DROPPED_IDS_KEY). Nintendo also keeps its own legacy key (fetch_nintendo.py).
DROPPED_IDS_KEY = "__dropped_ids_v1"


def load_dropped_ids(path: Path | None = None) -> dict[str, set[str]]:
    """Per-store ids the user removed from the library; never raises."""
    try:
        doc = json.loads((path or personal_path()).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    personal = doc.get("personal") if isinstance(doc, dict) else None
    raw = personal.get(DROPPED_IDS_KEY) if isinstance(personal, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {
        str(store): {str(i) for i in ids if i not in (None, "")}
        for store, ids in raw.items()
        if isinstance(ids, list)
    }


def _row_drop_candidates(row: dict[str, Any], key: str) -> set[str]:
    rid = row.get("id")
    appid = row.get("appid")
    return {
        c
        for c in (
            key,
            "" if rid is None else str(rid),
            "" if appid is None else str(appid),
        )
        if c
    }


def _is_dropped(row: dict[str, Any], dropped: dict[str, set[str]], key: str) -> bool:
    ids = dropped.get(str(row.get("store") or "steam"))
    if not ids:
        return False
    return bool(_row_drop_candidates(row, key) & ids)


def filter_user_dropped_rows(
    rows: Iterable[dict[str, Any]],
    *,
    key_fn: RowKeyFn | None = None,
    dropped: dict[str, set[str]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Drop prior catalog rows whose id is in ``personal.__dropped_ids_v1``."""
    active = load_dropped_ids() if dropped is None else dropped
    items = list(rows)
    if not active:
        return items, 0
    fn = key_fn or row_key_by_id
    kept: list[dict[str, Any]] = []
    for r in items:
        if _is_dropped(r, active, fn(r)):
            if dropped is None:
                prefiltered = getattr(_pending_local, "prefiltered", None)
                if prefiltered is None:
                    prefiltered = []
                    _pending_local.prefiltered = prefiltered
                prefiltered.append(dict(r))
        else:
            kept.append(r)
    return kept, len(items) - len(kept)


def _expire_returned_dropped_ids(
    fresh_rows: list[dict[str, Any]],
    *,
    key_fn: RowKeyFn,
    path: Path | None = None,
) -> None:
    """Remove dropped ids that a fresh store sync returned again; never raises."""
    target = path or personal_path()
    try:
        if not target.exists():
            return
        with personal_file_lock(target):
            _expire_returned_dropped_ids_locked(fresh_rows, key_fn=key_fn, target=target)
    except OSError:
        return


def _expire_returned_dropped_ids_locked(
    fresh_rows: list[dict[str, Any]],
    *,
    key_fn: RowKeyFn,
    target: Path,
) -> None:
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return
    if not isinstance(doc, dict):
        return
    personal = doc.get("personal")
    raw = personal.get(DROPPED_IDS_KEY) if isinstance(personal, dict) else None
    if not isinstance(raw, dict) or not raw:
        return
    returned: dict[str, set[str]] = {}
    for row in fresh_rows:
        store = str(row.get("store") or "steam")
        returned.setdefault(store, set()).update(_row_drop_candidates(row, key_fn(row)))
    changed = False
    updated: dict[str, list[str]] = {}
    for store, ids in raw.items():
        if not isinstance(ids, list):
            continue
        hit = returned.get(str(store), set())
        valid = [str(i) for i in ids if i not in (None, "")]
        kept = [i for i in valid if i not in hit]
        if len(kept) != len(valid):
            changed = True
        if kept:
            updated[str(store)] = kept
    if not changed:
        return
    personal[DROPPED_IDS_KEY] = updated
    try:
        safe_write_text(target, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    except OSError:
        return


def carry_forward_missing(
    fresh_rows: list[dict[str, Any]],
    existing_rows: list[dict[str, Any]],
    *,
    key_fn: RowKeyFn,
    now_iso: str | None = None,
) -> list[dict[str, Any]]:
    """Union prior catalog rows missing from the fresh fetch; tag them stale."""
    now = now_iso or datetime.now(UTC).isoformat()
    present = {key_fn(r) for r in fresh_rows}
    out: list[dict[str, Any]] = []
    for row in fresh_rows:
        merged = dict(row)
        merged[LAST_SEEN_FIELD] = now
        merged.pop(STALE_FIELD, None)
        merged.pop(STALE_SINCE_FIELD, None)
        out.append(merged)
    for old in existing_rows:
        if key_fn(old) in present:
            continue
        carried = dict(old)
        carried[STALE_FIELD] = True
        carried.setdefault(STALE_SINCE_FIELD, now)
        carried.setdefault(LAST_SEEN_FIELD, old.get(LAST_SEEN_FIELD))
        out.append(carried)
    return out


_pending_local = threading.local()


def _pending() -> dict[str, Any] | None:
    return getattr(_pending_local, "value", None)


def apply_carry_forward(
    games_out: list[dict[str, Any]],
    existing: dict[str, dict[str, Any]] | list[dict[str, Any]],
    *,
    key_fn: RowKeyFn,
    no_carry: bool = False,
    now_iso: str | None = None,
    current_rows: list[dict[str, Any]] | None = None,
    preserve_missing: bool = False,
) -> list[dict[str, Any]]:
    """Carry forward missing rows unless ``--rebuild`` / ``--no-carry``.

    ``current_rows`` is the actual upstream result of a dual-source fetcher.
    Rows in ``games_out`` outside that result were retained from the other
    source: they keep their missing state and never expire removal records.
    Removal records expire only after the catalog is written successfully.
    ``preserve_missing`` keeps prior rows unchanged when the fetch was incomplete.
    """
    dropped = load_dropped_ids()
    fresh_input = games_out
    retained_keys: set[str] = set()
    current_keys: set[str] = set()
    pruned_rows: list[dict[str, Any]] = []
    if current_rows is not None:
        current_keys = {key_fn(r) for r in current_rows}
        fresh_input = []
        combined: list[dict[str, Any]] = []
        for r in games_out:
            key = key_fn(r)
            if key in current_keys:
                fresh_input.append(r)
                combined.append(r)
            elif not _is_dropped(r, dropped, key):
                retained_keys.add(key)
                combined.append(r)
            else:
                pruned_rows.append(dict(r))
        games_out = combined
        fresh_input = [*fresh_input, *current_rows]
        # Dual-source fetchers may prune the other source before calling here.
        occupied = {key_fn(r) for r in games_out} | current_keys
        for r in getattr(_pending_local, "prefiltered", None) or []:
            key = key_fn(r)
            if key not in occupied and _is_dropped(r, dropped, key):
                pruned_rows.append(dict(r))
    _pending_local.prefiltered = []

    _pending_local.value = {
        "path": personal_path(),
        "key_fn": key_fn,
        "fresh": [dict(r) for r in fresh_input],
        "dual": current_rows is not None,
        "pruned": pruned_rows,
    }
    if no_carry:
        return games_out
    existing_rows = list(existing.values()) if isinstance(existing, dict) else list(existing)
    if dropped:
        fresh_keys = {key_fn(r) for r in games_out}
        pruned = 0
        kept: list[dict[str, Any]] = []
        for row in existing_rows:
            key = key_fn(row)
            if _is_dropped(row, dropped, key):
                if key not in fresh_keys:
                    pruned += 1
                    if preserve_missing:
                        restored = dict(row)
                    else:
                        restored = carry_forward_missing(
                            [], [row], key_fn=key_fn, now_iso=now_iso or datetime.now(UTC).isoformat()
                        )[0]
                    pruned_rows.append(restored)
                continue
            kept.append(row)
        existing_rows = kept
        if pruned:
            print(
                f"  Dropped {pruned} game(s) you removed while missing from the store.",
                flush=True,
            )
    carried = carry_forward_missing(
        games_out,
        existing_rows,
        key_fn=key_fn,
        now_iso=now_iso,
    )
    if retained_keys:
        for i, original in enumerate(games_out):
            if key_fn(original) in retained_keys:
                carried[i] = dict(original)
    added = len(carried) - len(games_out)
    if preserve_missing:
        previous = {key_fn(row): row for row in existing_rows}
        for i in range(len(games_out), len(carried)):
            carried[i] = dict(previous[key_fn(carried[i])])
        if added:
            print(
                f"  Incomplete fetch: kept {added} existing game(s) unchanged.",
                flush=True,
            )
        return carried
    if added:
        print(
            f"  Carried forward {added} game(s) missing from this fetch "
            f"(marked {STALE_FIELD}=true).",
            flush=True,
        )
    return carried


def row_key_by_id(row: dict[str, Any]) -> str:
    """Default carry-forward key for single-source library fetchers."""
    return str(row.get("id"))


def row_key_by_appid(row: dict[str, Any]) -> str:
    """Steam carry-forward key (appid primary, id fallback)."""
    return str(row.get("appid") or row.get("id"))


def refuse_empty_result(
    items: list[Any] | dict[Any, Any] | int,
    *,
    label: str,
    allow_empty: bool,
    output_path: Path | None = None,
) -> int | None:
    """Return exit code 2 when result is empty and --allow-empty was not passed."""
    count = items if isinstance(items, int) else len(items)
    if count or allow_empty:
        return None
    where = f" ({output_path})" if output_path else ""
    print(
        f"ERROR: {label} returned 0 items{where} — refusing to overwrite existing file.\n"
        "If this is genuinely empty, re-run with --allow-empty.",
        file=sys.stderr,
        flush=True,
    )
    return 2


def _previous_game_count(output_path: Path | None) -> int | None:
    """Read a prior catalog size from disk. Resilient to malformed JSON or
    schema drift — callers should treat None as 'no baseline'.

    Supports library catalogs (``game_count`` / ``games``), free-claims feeds
    (``items``), and ITAD price files (``count`` / ``by_key``).
    """
    if output_path is not None:
        output_path = resolve_catalog_path(output_path)
    if output_path is None or not output_path.exists():
        return None
    try:
        data = json.loads(output_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    for key in ("game_count", "count"):
        value = data.get(key)
        if isinstance(value, int) and value >= 0:
            return value
    for key in ("games", "items"):
        value = data.get(key)
        if isinstance(value, list):
            return len(value)
    by_key = data.get("by_key")
    if isinstance(by_key, dict):
        return len(by_key)
    return None


def refuse_drift_result(
    items: list[Any] | dict[Any, Any] | int,
    *,
    label: str,
    allow_drift: bool,
    output_path: Path | None,
    threshold: float = 0.5,
) -> int | None:
    """Return exit code 3 when the new result is sharply smaller than the
    previous on-disk file.

    Pairs with ``refuse_empty_result`` so a fetcher whose API silently returns
    3 rows instead of the usual 600 fails loudly instead of overwriting good
    data. ``threshold`` is the fraction of the previous count the new count
    must clear (default 0.5 — i.e. anything <50% of the last successful run is
    refused). ``--allow-drift`` opts out (delisted accounts, region swaps,
    etc.).

    First-run behavior: when no previous file exists or it has no count
    field, this function returns None (no baseline → can't measure drift).
    """
    new_count = items if isinstance(items, int) else len(items)
    prev = _previous_game_count(output_path)
    if prev is None or prev <= 0 or allow_drift:
        return None
    # Strict-less so a result that exactly matches the floor is allowed.
    floor = max(1, int(prev * threshold))
    if new_count >= floor:
        return None
    pct = (new_count / prev * 100) if prev else 0.0
    where = f" ({output_path})" if output_path else ""
    print(
        f"ERROR: {label} returned {new_count} items{where}, but the previous run "
        f"had {prev} (≈{pct:.0f}% — under the {int(threshold * 100)}% floor).\n"
        "Likely a broken auth or upstream API. If this drop is real, re-run with --allow-drift.",
        file=sys.stderr,
        flush=True,
    )
    return 3


def guard_catalog_write(
    items: list[Any] | int,
    *,
    label: str,
    output_path: Path | None,
    allow_empty: bool = False,
    allow_drift: bool = False,
    threshold: float = 0.5,
) -> int | None:
    """Run the empty-result and drift guards as one unit.

    Returns the refusal exit code (``2`` empty, ``3`` drift) or ``None`` when the
    write may proceed. Combining both checks in a single call is what keeps a
    fetcher from running one guard and forgetting the other (or skipping them):
    callers route the write through :func:`write_catalog_guarded`, which always
    consults this before touching disk.
    """
    empty_exit = refuse_empty_result(
        items, label=label, allow_empty=allow_empty, output_path=output_path
    )
    if empty_exit is not None:
        return empty_exit
    return refuse_drift_result(
        items,
        label=label,
        allow_drift=allow_drift,
        output_path=output_path,
        threshold=threshold,
    )


def write_catalog_guarded(
    path: Path,
    text: str,
    *,
    count: list[Any] | int,
    label: str,
    allow_empty: bool = False,
    allow_drift: bool = False,
    threshold: float = 0.5,
) -> int:
    """Guarded atomic catalog write.

    Runs :func:`guard_catalog_write` and only writes when it passes. Returns
    ``0`` after a successful write, or the guard's refusal exit code (``2``/``3``)
    without writing. Because the guard runs *inside* this call, a fetcher that
    routes its write here cannot accidentally overwrite a good catalog with an
    empty or sharply-shrunken result.
    """
    refused = guard_catalog_write(
        count,
        label=label,
        output_path=path,
        allow_empty=allow_empty,
        allow_drift=allow_drift,
        threshold=threshold,
    )
    if refused is not None:
        return refused
    write_catalog_text(path, text)
    return 0


def load_existing_games(path: Path, *, id_key: str = "id") -> dict[str, dict[str, Any]]:
    path = catalog_sync.tracked(resolve_catalog_path(path))
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    games = data.get("games") or []
    return {str(g[id_key]): g for g in games if isinstance(g, dict) and g.get(id_key) is not None}


def write_games_json(
    path: Path,
    *,
    store: str,
    games: list[dict[str, Any]],
    dry_run: bool = False,
) -> bool:
    """Write games_*.json atomically with a rotated backup.

    Routes through ``shared.safe_write.safe_write_text``: the previous on-disk
    file is copied to ``data/games_backups/<stem>/`` (keeping the last 10
    successful runs), then the new content is written via temp file +
    os.replace so a kill-mid-write cannot leave a truncated file.
    """
    path = resolve_catalog_path(path)
    payload = {
        "fetched_at": datetime.now(UTC).isoformat(),
        "store": store,
        "game_count": len(games),
        "games": games,
    }
    if dry_run:
        return False
    pending = _pending()
    if pending is not None:
        pending["compact"] = True
    _write_with_pending(path, dumps_games_json(payload))
    return True


def print_id_diff(
    existing_ids: set[str],
    new_ids: set[str],
    *,
    label: str = "Summary",
) -> tuple[set[str], set[str]]:
    added = new_ids - existing_ids
    removed = existing_ids - new_ids
    print(f"\n{label}: {len(new_ids)} rows ({len(added)} new, {len(removed)} dropped from file)")
    if added:
        print(f"  New ids: {len(added)}")
    if removed:
        print(f"  Removed ids: {len(removed)}")
    return added, removed


# Image fields owned by a store fetcher only when the fetcher actually has a URL.
# When the fresh row's value is falsy we keep whatever's cached — typically the
# Steam-CDN URL written by enrich_cross_store_images.py — instead of clobbering
# enrichment back to None on every fetcher rerun.
_IMAGE_KEYS = frozenset({"header_image", "library_image"})

# Fields written by enrich scripts (reviews, HLTB, co-op tags), not store fetchers.
ENRICHMENT_FIELDS = (
    "steam_review_percent",
    "steam_review_count",
    "steam_review_desc",
    "hltb_main_hours",
    "hltb_main_extra_hours",
    "hltb_completionist_hours",
    "hltb_match_confidence",
    "hltb_name",
    "coop_online",
    "coop_local",
    "metacritic_score",
    "developers",
    "publishers",
    "controller_support",
    "early_access",
    "acquired_at",
    "steam_appid",
    "steam_reviews_fetched_at",
    "steam_reviews_checked_at",
    "steam_tags_appid",
    "steam_filled_fields",
    "steam_applied_override",
    "protondb_appid",
    "steam_cover_reset",
    "steam_cleared_fields",
)

# Pricing legitimately drops to 0/empty (free game, sale ends) — allow overwrite.
_ALLOW_EMPTY_OVERWRITE = frozenset(
    {"price", "price_initial", "discount_percent", "currency", "store_noise", "psn_plus", "psn_locked"}
)


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if value is False:
        return True
    if isinstance(value, (int, float)) and value == 0:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return False


_REVIEW_GROUP = ("steam_review_percent", "steam_review_count", "steam_review_desc")


def _has_review_percent(row: dict) -> bool:
    value = row.get("steam_review_percent")
    if value is None or value == "" or isinstance(value, bool):
        return False
    if value == 0:
        # A backed 0% is a real score.
        count = row.get("steam_review_count")
        return isinstance(count, (int, float)) and count > 0
    return True


def _tracks_steam_fill(row: dict) -> bool:
    return row.get(STEAM_TAGS_APPID_FIELD) is not None or bool(row.get(STEAM_FILLED_FIELDS_FIELD))


def carry_enrichment(
    winner: dict,
    loser: dict | None,
    *,
    authoritative: frozenset[str] = frozenset(),
) -> dict:
    """Copy enricher-written fields from the displaced row when the winner lacks them.

    ``authoritative`` names fields the winner freshly supplied; an explicit False
    there (for example, Early Access ended) is kept.
    """
    if not loser:
        return winner
    out = dict(winner)
    for key in ENRICHMENT_FIELDS:
        if key in _REVIEW_GROUP or key == STEAM_FILLED_FIELDS_FIELD:
            continue
        win_val = out.get(key)
        lose_val = loser.get(key)
        if key in authoritative and win_val is False:
            continue
        if (win_val is None or win_val == "" or win_val is False) and lose_val not in (
            None,
            "",
            False,
        ):
            out[key] = lose_val

    if (
        loser.get(LEGACY_STORE_FIELDS_FIELD)
        and not out.get(LEGACY_STORE_FIELDS_FIELD)
        and out.get(STEAM_TAGS_APPID_FIELD) is None
    ):
        out[LEGACY_STORE_FIELDS_FIELD] = dict(loser[LEGACY_STORE_FIELDS_FIELD])

    # Store fetchers rebuild these as empty lists or null; keep earlier enrichment.
    steam_filled = loser.get(STEAM_FILLED_FIELDS_FIELD) or []
    legacy_store = loser.get(LEGACY_STORE_FIELDS_FIELD) or {}
    for key in ("genres", "release_date"):
        if _is_empty(out.get(key)) and not _is_empty(loser.get(key)):
            if key in steam_filled or (
                isinstance(legacy_store, dict)
                and key in legacy_store
                and legacy_store[key] == loser.get(key)
            ):
                out[key] = loser[key]

    winner_scored = _has_review_percent(winner)
    loser_scored = _has_review_percent(loser)
    if not winner_scored and loser_scored:
        for key in _REVIEW_GROUP:
            if key in loser:
                out[key] = loser[key]
            else:
                out.pop(key, None)
        for key in ("steam_reviews_fetched_at", "steam_reviews_checked_at"):
            if loser.get(key):
                out[key] = loser[key]
    elif not winner_scored and not loser_scored:
        for key in _REVIEW_GROUP:
            if key not in out and key in loser:
                out[key] = loser[key]

    if _tracks_steam_fill(winner):
        # Incremental refresh reused a cached row: its provenance is already known,
        # including fields a store merge removed from that list.
        kept = list(winner.get(STEAM_FILLED_FIELDS_FIELD) or [])
        same = winner.get(STEAM_TAGS_APPID_FIELD) in (None, loser.get(STEAM_TAGS_APPID_FIELD))
        if same:
            for key in loser.get(STEAM_FILLED_FIELDS_FIELD) or []:
                if (
                    key not in kept
                    and (key in ENRICHMENT_FIELDS or key in ("genres", "release_date"))
                    and _is_empty(winner.get(key))
                    and not _is_empty(loser.get(key))
                    and out.get(key) == loser.get(key)
                ):
                    kept.append(key)
    else:
        # A store refresh that supplied the field itself is no longer a Steam fill.
        kept = [
            key
            for key in (loser.get(STEAM_FILLED_FIELDS_FIELD) or [])
            if key not in FILL_IF_MISSING_FIELDS
            or _is_empty(winner.get(key))
        ]
    if kept:
        out[STEAM_FILLED_FIELDS_FIELD] = kept
    else:
        out.pop(STEAM_FILLED_FIELDS_FIELD, None)
    return out


def carry_enrichment_from_catalog(
    rows: list[dict[str, Any]],
    path: Path,
    *,
    key_fn: RowKeyFn = row_key_by_id,
) -> list[dict[str, Any]]:
    """Keep enricher-written fields across a fetcher that rebuilds rows from scratch."""
    try:
        prior = json.loads(catalog_file(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return rows
    prior_rows = prior.get("games") if isinstance(prior, dict) else None
    if not isinstance(prior_rows, list):
        return rows
    by_key = {key_fn(r): r for r in prior_rows if isinstance(r, dict)}
    result = []
    for r in rows:
        prior_row = by_key.get(key_fn(r))
        out = carry_enrichment(r, prior_row)
        record_legacy_store_fields(out, r, prior_row, FILL_IF_MISSING_FIELDS)
        result.append(out)
    return result


def merge_cached_row(
    fresh: dict[str, Any],
    cached: dict[str, Any] | None,
    *,
    authoritative: frozenset[str],
    hltb_updated: bool = False,
    hltb_keys: tuple[str, ...] = (
        "hltb_main_hours",
        "hltb_main_extra_hours",
        "hltb_completionist_hours",
        "hltb_match_confidence",
        "hltb_name",
    ),
) -> dict[str, Any]:
    """Overlay fetcher-authoritative fields onto cached row, preserving enrichment."""
    if not cached:
        return fresh
    merged = dict(cached)
    supplied: list[str] = []
    for key in authoritative:
        if key not in fresh:
            continue
        if key in _IMAGE_KEYS and not fresh[key]:
            continue
        if (
            key not in _ALLOW_EMPTY_OVERWRITE
            and _is_empty(fresh[key])
            and not _is_empty(merged.get(key))
        ):
            continue
        merged[key] = fresh[key]
        if (
            key in FILL_IF_MISSING_FIELDS
            and not _is_empty(fresh[key])
            and key not in (fresh.get(STEAM_FILLED_FIELDS_FIELD) or [])
        ):
            supplied.append(key)
    if supplied:
        drop_steam_fill_provenance(merged, supplied)
        record_legacy_store_fields(merged, fresh, cached, supplied)
    if hltb_updated:
        for key in hltb_keys:
            fresh_val = fresh.get(key)
            if _is_empty(fresh_val) and not _is_empty(merged.get(key)):
                continue
            merged[key] = fresh_val
    _apply_monotonic_play_dates(merged, cached, fresh)
    return merged


def _nonempty_iso(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _apply_monotonic_play_dates(
    merged: dict[str, Any],
    cached: dict[str, Any],
    fresh: dict[str, Any],
) -> None:
    """Keep play dates from regressing when a flaky API returns an older snapshot."""
    lasts = [
        v
        for v in (
            _nonempty_iso(cached.get("last_played")),
            _nonempty_iso(fresh.get("last_played")),
        )
        if v
    ]
    if lasts:
        merged["last_played"] = max(lasts)
    firsts = [
        v
        for v in (
            _nonempty_iso(cached.get("first_played")),
            _nonempty_iso(fresh.get("first_played")),
        )
        if v
    ]
    if firsts:
        merged["first_played"] = min(firsts)


RowBuilder = Callable[..., dict[str, Any]]
