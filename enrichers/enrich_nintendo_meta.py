"""Backfill Nintendo eShop catalog metadata onto Nintendo library + wishlist rows.

Steam title matching cannot cover Switch exclusives, so Nintendo rows are
resolved against Nintendo's own US catalog instead (see
``clients/nintendo_catalog.py``):

  - library rows: VGC ``application_id`` (title id) -> NSUID via the eShop
    redirect; receipt-only rows without a title id use a strict exact-title
    search.
  - wishlist rows: already carry the NSUID (``nintendo_product_id``).

Written onto each matched row: namespaced ``nintendo_*`` catalog fields plus
the display fields they drive (genres, release_date, publishers, developers,
header_image, store_url). Nintendo data wins over Steam-derived values on
Nintendo rows; Steam enrichers only fill what is still empty afterward.

Cache: ``cache/nintendo_catalog_map.json``. Title ids never change NSUID, so
the slow redirect lookup runs once per title. Unlisted titles are cached as
``false``; pass ``--retry-misses`` to revisit them.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from clients.nintendo_catalog import (
    CATALOG_FIELDS,
    NintendoCatalogError,
    NintendoCatalogKeyError,
    catalog_fields,
    fetch_records,
    is_title_id,
    project_nintendo_catalog,
    resolve_nsuid,
    search_exact_title,
    sku_for_nsuid,
)
from fetchers._base import catalog_file, configure_stdout, write_catalog_text
from fetchers._progress import HeartbeatTimer, RunStats, started
from fetchers.nintendo_hybrid import norm_nintendo_title, repair_nintendo_purchase_release_dates
from shared.library_noise import is_library_noise_row
from shared.profile_paths import cache_json_path
from shared.safe_write import safe_write_text

RESOLVE_DELAY_SEC = 0.25
SAVE_EVERY_N_LOOKUPS = 25

STORE_FILES: list[tuple[str, str]] = [
    ("games_nintendo.json", "nintendo"),
    ("games_wishlist_nintendo.json", "wishlist"),
]

DISPLAY_FIELDS = (
    "genres",
    "release_date",
    "publishers",
    "developers",
    "header_image",
    "library_image",
    "store_url",
)


def mapping_file() -> Path:
    return cache_json_path("nintendo_catalog_map.json")


def load_mapping() -> dict[str, Any]:
    path = mapping_file()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_mapping(mapping: dict[str, Any]) -> None:
    mapping["fetched_at"] = datetime.now(UTC).isoformat()
    path = mapping_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_write_text(path, json.dumps(mapping, indent=2, ensure_ascii=False))


def row_key(store: str, row: dict[str, Any]) -> str:
    return f"{store}:{row.get('id')}"


def is_eligible(row: dict[str, Any]) -> bool:
    return not is_library_noise_row(row, "nintendo")


def _snapshot(row: dict[str, Any]) -> dict[str, Any]:
    return {k: row.get(k) for k in (*CATALOG_FIELDS, *DISPLAY_FIELDS) if k != "nintendo_catalog_at"}


def apply_record(row: dict[str, Any], record: dict[str, Any], now_iso: str) -> bool:
    """Write catalog fields + projection; returns True when anything visible changed."""
    before = _snapshot(row)
    for key, value in catalog_fields(record, now_iso=now_iso).items():
        if value in (None, [], ""):
            row.pop(key, None)
        else:
            row[key] = value
    project_nintendo_catalog(row)
    return _snapshot(row) != before


def _load_catalog(filename: str) -> dict[str, Any] | None:
    path = catalog_file(Path(filename))
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("games"), list) else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Backfill Nintendo eShop catalog metadata onto Nintendo library + wishlist rows."
    )
    parser.add_argument(
        "--stores",
        nargs="+",
        choices=[s[1] for s in STORE_FILES],
        metavar="STORE",
        help="Only process these catalogs: nintendo, wishlist (default: both).",
    )
    parser.add_argument(
        "--retry-misses",
        action="store_true",
        help="Retry titles previously cached as not listed on the US eShop.",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Re-fetch catalog records for rows that are already enriched.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show counts without writing catalogs or the cache.",
    )
    args = parser.parse_args(argv)
    configure_stdout()
    t0 = started("enrich_nintendo_meta")
    stats = RunStats()

    store_files = STORE_FILES
    if args.stores:
        wanted = set(args.stores)
        store_files = [s for s in STORE_FILES if s[1] in wanted]

    mapping = load_mapping()
    title_to_nsuid: dict[str, Any] = dict(mapping.get("title_to_nsuid") or {})
    title_search: dict[str, Any] = dict(mapping.get("title_search") or {})
    nsuid_misses: dict[str, Any] = dict(mapping.get("nsuid_misses") or {})
    if args.retry_misses:
        title_to_nsuid = {k: v for k, v in title_to_nsuid.items() if v}
        title_search = {k: v for k, v in title_search.items() if v}
        nsuid_misses = {}

    def persist(**extra: Any) -> None:
        if args.dry_run:
            return
        save_mapping(
            {
                **mapping,
                **extra,
                "title_to_nsuid": title_to_nsuid,
                "title_search": title_search,
                "nsuid_misses": nsuid_misses,
            }
        )

    catalogs: list[tuple[str, str, dict[str, Any]]] = []
    for filename, store in store_files:
        data = _load_catalog(filename)
        if data is None:
            continue
        if store == "nintendo":
            data["games"], dates_repaired = repair_nintendo_purchase_release_dates(data["games"])
            if dates_repaired:
                print(f"  moved {dates_repaired} purchase date(s) out of release_date", flush=True)
        catalogs.append((filename, store, data))
    if not catalogs:
        stats.warn("No Nintendo library or wishlist catalog on disk - fetch Nintendo first.")
        return stats.finish("enrich_nintendo_meta", t0, exit_code=0)

    session = requests.Session()
    hb = HeartbeatTimer(45.0)
    now_iso = datetime.now(UTC).isoformat()

    # Phase 1: decide the NSUID (or a direct search hit) for every eligible row.
    pending: list[tuple[str, dict[str, Any]]] = []
    for _filename, store, data in catalogs:
        for row in data["games"]:
            if not isinstance(row, dict) or not is_eligible(row):
                continue
            if row.get("nintendo_nsuid") and not args.refresh:
                project_nintendo_catalog(row)
                continue
            pending.append((store, row))

    row_nsuid: dict[int, str] = {}
    search_hits: dict[int, dict[str, Any]] = {}
    no_match: set[str] = set()
    lookups = 0
    try:
        for i, (store, row) in enumerate(pending, 1):
            hb.tick_progress(i, len(pending), "resolve Nintendo titles", str(row.get("name") or "")[:40])
            key = row_key(store, row)
            if store == "wishlist":
                nsuid = str(row.get("nintendo_product_id") or row.get("nintendo_nsuid") or "")
                if nsuid:
                    row_nsuid[id(row)] = nsuid
                else:
                    no_match.add(key)
                continue
            if row.get("nintendo_nsuid"):
                row_nsuid[id(row)] = str(row["nintendo_nsuid"])
                continue
            title_id = str(row.get("application_id") or "").strip().lower()
            if is_title_id(title_id):
                cached = title_to_nsuid.get(title_id)
                if cached is None:
                    cached = resolve_nsuid(title_id, session=session)
                    lookups += 1
                    if cached is not None:
                        title_to_nsuid[title_id] = cached
                    time.sleep(RESOLVE_DELAY_SEC)
                if cached:
                    row_nsuid[id(row)] = str(cached)
                elif cached is False:
                    no_match.add(key)
                else:
                    stats.warn(f"eShop lookup failed for {row.get('name')} - will retry next run")
            else:
                title_key = norm_nintendo_title(str(row.get("name") or ""))
                if not title_key:
                    continue
                cached = title_search.get(title_key)
                if cached is None:
                    hit = search_exact_title(str(row.get("name") or ""), session=session)
                    lookups += 1
                    if hit and hit.get("nsuid"):
                        title_search[title_key] = str(hit["nsuid"])
                        search_hits[id(row)] = hit
                        cached = str(hit["nsuid"])
                    else:
                        title_search[title_key] = False
                        cached = False
                if cached:
                    row_nsuid[id(row)] = str(cached)
                else:
                    no_match.add(key)
            if lookups and lookups % SAVE_EVERY_N_LOOKUPS == 0:
                persist()

        # Phase 2: batch-fetch catalog records.
        skus = {
            sku_for_nsuid(n)
            for rid, n in row_nsuid.items()
            if rid not in search_hits and (args.refresh or n not in nsuid_misses)
        }
        print(f"Fetching {len(skus)} Nintendo catalog record(s)...", flush=True)
        records = fetch_records(sorted(skus), session=session) if skus else {}
    except NintendoCatalogKeyError as exc:
        stats.error(str(exc))
        return stats.finish("enrich_nintendo_meta", t0, exit_code=1)
    except NintendoCatalogError as exc:
        persist()
        stats.error(str(exc))
        return stats.finish("enrich_nintendo_meta", t0, exit_code=1)

    # Share title-search results with every row that resolved to the same NSUID.
    records = dict(records)
    for rid, hit in search_hits.items():
        nsuid = row_nsuid.get(rid)
        if nsuid is not None and hit:
            records[sku_for_nsuid(nsuid)] = hit

    # Phase 3: apply records onto rows.
    rows_updated = 0
    rows_matched = 0
    for _filename, store, data in catalogs:
        file_updated = 0
        for row in data["games"]:
            if not isinstance(row, dict):
                continue
            rid = id(row)
            nsuid = row_nsuid.get(rid)
            if nsuid is None:
                if row.get("nintendo_nsuid"):
                    rows_matched += 1
                continue
            record = search_hits.get(rid) or records.get(sku_for_nsuid(nsuid))
            if not record:
                nsuid_misses[nsuid] = False
                no_match.add(row_key(store, row))
                continue
            rows_matched += 1
            nsuid_misses.pop(nsuid, None)
            if apply_record(row, record, now_iso):
                file_updated += 1
        rows_updated += file_updated
        stats.ok += file_updated
        print(f"  {store}: {file_updated} row(s) updated", flush=True)

    total_eligible = sum(
        1 for _f, _s, data in catalogs for row in data["games"] if isinstance(row, dict) and is_eligible(row)
    )
    print(
        f"Matched {rows_matched}/{total_eligible} Nintendo rows; "
        f"{len(no_match)} not listed on the US eShop; {lookups} new lookup(s)."
        + ("  [dry run, not written]" if args.dry_run else ""),
        flush=True,
    )

    if not args.dry_run:
        for filename, _store, data in catalogs:
            write_catalog_text(Path(filename), json.dumps(data, indent=2, ensure_ascii=False))
        persist(
            rows_updated=rows_updated,
            rows_matched=rows_matched,
            no_match=sorted(no_match),
        )

    return stats.finish(
        "enrich_nintendo_meta", t0, exit_code=0, extra=f"{rows_updated} rows updated"
    )


if __name__ == "__main__":
    raise SystemExit(main())
