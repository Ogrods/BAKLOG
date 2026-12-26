"""Backfill HowLongToBeat hours for any games_*.json row missing hltb_main_hours.

Walks every per-store JSON in the project, finds rows where hltb_main_hours is
null, and looks them up via hltb_client.HltbClient. A persistent mapping cache
(cache/hltb_map.json, keyed `${store}:${id}`) means re-runs only retry rows that
previously failed - so this is cheap to run on a cron.

Negative lookups are cached as the literal value False so retries don't spam
HowLongToBeat. Pass --retry-misses to force re-lookup of those.

If HowLongToBeat's search API is down (many consecutive empty results with no
exceptions, or a streak of request errors), stop early so we do not poison the
map with False for the whole library. Mid-run catalog flushes keep already-matched
hours on disk.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from clients.hltb_client import HltbClient
from clients.itch_game import itch_is_videogame as _itch_is_videogame
from fetchers._base import catalog_file, configure_stdout, write_catalog_text
from fetchers._progress import HeartbeatTimer, RunStats, started
from shared.profile_paths import cache_json_path
from shared.safe_write import safe_write_text


def mapping_file() -> Path:
    return cache_json_path("hltb_map.json")


QUERY_DELAY_SEC = 0.15  # light spacing; each lookup is ~7s network-bound
LOOKUP_NETWORK_SEC = 7.5  # used for ETA (matches UI modal formula)
SAVE_EVERY_N_LOOKUPS = 25
HEARTBEAT_EVERY = 25
# Soft API outage: empty search() with no exception looks like "no match".
CONSECUTIVE_EMPTY_ABORT = 15
# Hard API outage: token/search JSON failures (Fastly challenge HTML, etc.).
CONSECUTIVE_ERROR_ABORT = 5

STORE_FILES = [
    ("games_steam.json", "steam", None),
    ("games_gog.json", "gog", None),
    ("games_psn.json", "psn", None),
    ("games_epic.json", "epic", None),
    ("games_amazon.json", "amazon", None),
    ("games_xbox.json", "xbox", None),
    ("games_battlenet.json", "battlenet", None),
    ("games_ubisoft.json", "ubisoft", None),
    ("games_nintendo.json", "nintendo", None),
    ("games_wishlist.json", "wishlist", None),
    ("games_humble.json", "humble", None),
    ("games_itch.json", "itch", _itch_is_videogame),
    ("games_ea.json", "ea", None),
]

HLTB_FIELDS = (
    "hltb_id",
    "hltb_name",
    "hltb_main_hours",
    "hltb_main_extra_hours",
    "hltb_completionist_hours",
    "hltb_match_confidence",
)


def estimate_lookup_seconds(pending: int) -> float:
    """Wall-clock estimate for *pending* live HLTB network lookups."""
    n = max(0, int(pending))
    return n * (QUERY_DELAY_SEC + LOOKUP_NETWORK_SEC)


def load_mapping() -> dict:
    path = mapping_file()
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def save_mapping(mapping: dict) -> None:
    mapping["fetched_at"] = datetime.now(UTC).isoformat()
    path = mapping_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_write_text(path, json.dumps(mapping, indent=2, ensure_ascii=False))


def _flush_catalog(rel: Path, data: dict, games: list) -> None:
    data["game_count"] = len(games)
    write_catalog_text(rel, json.dumps(data, indent=2, ensure_ascii=False))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--retry-misses",
        action="store_true",
        help="Re-attempt rows previously cached as having no HLTB match.",
    )
    parser.add_argument(
        "--store",
        choices=[s for _, s, _ in STORE_FILES],
        help="Only enrich one store (default: all).",
    )
    args = parser.parse_args()
    configure_stdout()

    t0 = started("enrich_hltb")
    stats = RunStats()
    hltb = HltbClient()
    mapping = load_mapping()
    grand_lookups = 0
    grand_updated = 0
    consecutive_empty = 0
    consecutive_errors = 0
    api_outage = False
    api_error_outage = False
    # Pre-pass: count pending lookups so the run prints an up-front time estimate
    # (each lookup is ~7.5s network-bound, so a large backlog can run for a while).
    pending_lookups = 0
    for filename, store, row_filter in STORE_FILES:
        if args.store and args.store != store:
            continue
        path = catalog_file(Path(filename))
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        games = data.get("games", [])
        eligible = games if row_filter is None else [g for g in games if row_filter(g)]
        missing = [g for g in eligible if g.get("hltb_main_hours") is None]
        for g in missing:
            key = f"{store}:{g.get('id')}"
            cached = mapping.get(key)
            if cached is False and not args.retry_misses:
                continue
            if isinstance(cached, dict):
                continue
            pending_lookups += 1
    est_sec = estimate_lookup_seconds(pending_lookups)
    print(
        f"  ~{pending_lookups} HLTB lookups pending "
        f"(est. {int(est_sec // 60)}m at ~{QUERY_DELAY_SEC + LOOKUP_NETWORK_SEC:.1f}s each)",
        flush=True,
    )
    # Wall-clock heartbeat: HLTB network lookups are slow and often miss, so a
    # batch of new lookups (e.g. a fresh GOG library) can stay silent well past
    # the dev server's 180s stall watchdog and get force-killed. Ticked before
    # each lookup so silence never approaches that ceiling.
    hb = HeartbeatTimer(45.0)

    for filename, store, row_filter in STORE_FILES:
        if api_outage:
            break
        if args.store and args.store != store:
            continue
        rel = Path(filename)
        path = catalog_file(rel)
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        games = data.get("games", [])
        eligible = games if row_filter is None else [g for g in games if row_filter(g)]
        missing = [g for g in eligible if g.get("hltb_main_hours") is None]
        if not missing:
            print(f"=== {filename}: nothing to enrich ===", flush=True)
            continue
        filter_note = f" ({len(eligible)} eligible)" if row_filter is not None else ""
        print(
            f"\n=== {filename}: {len(missing)}/{len(games)} need HLTB{filter_note} ===",
            flush=True,
        )
        hb.reset()
        updated = 0
        store_lookups = 0
        store_hits = 0
        store_misses = 0
        store_skipped = 0
        processed = 0
        catalog_dirty = False
        for i, g in enumerate(missing, 1):
            if api_outage:
                break
            key = f"{store}:{g.get('id')}"
            cached = mapping.get(key)
            processed += 1
            hb.tick(
                f"{filename}: [{i}/{len(missing)}] {store_lookups} lookups "
                f"(+{store_hits} hits) - still working"
            )

            if cached is False and not args.retry_misses:
                store_skipped += 1
                if processed % HEARTBEAT_EVERY == 0:
                    hb.tick(
                        f"[{i}/{len(missing)}] skipped {store_skipped} cached misses, "
                        f"{store_lookups} lookups (+{store_hits} hits) - still working"
                    )
                    hb.reset()
                continue

            if isinstance(cached, dict):
                hit = cached
            else:
                time.sleep(QUERY_DELAY_SEC)
                try:
                    hit = hltb.lookup(g.get("name") or "")
                except Exception as e:
                    consecutive_empty = 0
                    consecutive_errors += 1
                    stats.warn(f"hltb error for {g.get('name')!r}: {e}")
                    if consecutive_errors >= CONSECUTIVE_ERROR_ABORT:
                        api_outage = True
                        api_error_outage = True
                        print(
                            f"  HLTB search API appears down: {consecutive_errors} "
                            "consecutive lookup errors. "
                            "Stopping so we do not keep retrying a blocked client. "
                            "Bump howlongtobeatpy or retry later; "
                            "use Shift+click / --retry-misses after a fix.",
                            flush=True,
                        )
                        break
                    continue
                consecutive_errors = 0
                grand_lookups += 1
                store_lookups += 1
                if hit:
                    consecutive_empty = 0
                    store_hits += 1
                    mapping[key] = hit
                else:
                    consecutive_empty += 1
                    store_misses += 1
                    mapping[key] = False
                    if consecutive_empty >= CONSECUTIVE_EMPTY_ABORT:
                        api_outage = True
                        print(
                            f"  HLTB search API appears down: {consecutive_empty} "
                            f"consecutive empty lookups with no errors. "
                            "Stopping so we do not cache more misses. "
                            "Bump howlongtobeatpy or retry later; "
                            "use Shift+click / --retry-misses after a fix.",
                            flush=True,
                        )
                if grand_lookups % SAVE_EVERY_N_LOOKUPS == 0 or api_outage:
                    save_mapping(mapping)
                if api_outage:
                    break

            if not hit:
                continue

            for field in HLTB_FIELDS:
                if hit.get(field) is not None:
                    g[field] = hit[field]
            updated += 1
            grand_updated += 1
            catalog_dirty = True
            stats.ok += 1
            if updated % SAVE_EVERY_N_LOOKUPS == 0:
                print(
                    f"  [{i}/{len(missing)}] {updated} updated so far "
                    f"({g.get('name')} -> {hit.get('hltb_main_hours')}h, "
                    f"match {hit.get('hltb_match_confidence')})",
                    flush=True,
                )
                _flush_catalog(rel, data, games)
                catalog_dirty = False
                hb.reset()

        if catalog_dirty or updated:
            _flush_catalog(rel, data, games)
        print(
            f"  saved {updated} HLTB updates to {filename} "
            f"({store_lookups} lookups: {store_hits} hits, {store_misses} no-match, "
            f"{store_skipped} skipped from cache)",
            flush=True,
        )
        save_mapping(mapping)

    save_mapping(mapping)
    stats.ok = grand_updated
    exit_code = 1 if api_outage else 0
    extra = f"{grand_lookups} lookups, {grand_updated} updated"
    if api_error_outage:
        extra += f", aborted after {CONSECUTIVE_ERROR_ABORT} consecutive lookup errors"
    elif api_outage:
        extra += f", aborted after {CONSECUTIVE_EMPTY_ABORT} consecutive empty searches"
    return stats.finish(
        "enrich_hltb",
        t0,
        exit_code=exit_code,
        extra=extra,
    )


if __name__ == "__main__":
    raise SystemExit(main())
