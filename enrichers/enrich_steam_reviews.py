"""Backfill steam_review_percent for non-Steam library rows.

For each game in any non-Steam games_*.json that lacks a steam_review_percent,
search Steam's store for a matching title, then pull the review summary. Saves
a small mapping file so repeat runs are fast. Pass --retry-misses to re-attempt
rows previously cached as having no Steam app match (appid 0).

Covered stores: gog, epic, psn, amazon, xbox, battlenet, ubisoft, nintendo, humble, itch,
ea, plus the non-Steam wishlists (games_wishlist_<store>.json).

itch.io: only videogame rows per itch_game.itch_is_videogame (skips tools, assets, etc.).
"""

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

from auth import resolve_env
from clients.itch_game import itch_is_videogame as _itch_is_videogame
from clients.steam_client import SteamClient
from clients.steam_metadata import clear_steam_filled_fields
from fetchers._base import catalog_file, configure_stdout, write_catalog_text
from fetchers._progress import HeartbeatTimer, RunStats, started
from shared.profile_paths import cache_json_path, personal_path
from shared.review_freshness import (
    REFRESH_BATCH,
    apply_review_summary,
    clear_review_fields,
    mark_review_checked,
    stalest_rows,
)
from shared.safe_write import safe_write_text
from shared.steam_match import (
    WISHLIST_STORE_FILES,
    migrate_legacy_wishlist_keys,
    pick_appid,
    search_title_variants,
    steam_map_key,
)

# Section of steam_review_map.json recording which per-game overrides were last
# applied, so removing an override can be told apart from "never set".
OVERRIDES_SECTION = "__overrides"
APPLIED_OVERRIDE_FIELD = "steam_applied_override"
# Stop searching after this many back-to-back failed searches (rate limit / offline).
MAX_SEARCH_FAILURES = 5


class SearchFailed(Exception):
    """Steam store search could not be completed (HTTP error or network failure)."""


def mapping_file() -> Path:
    return cache_json_path("steam_review_map.json")
SEARCH_DELAY_SEC = 0.4
SEARCH_URL = "https://store.steampowered.com/api/storesearch/"
HEADERS = {"User-Agent": "Mozilla/5.0 backlog/1.0"}

STORE_FILES: list[tuple[str, str, Callable[[dict], bool] | None]] = [
    ("games_gog.json", "gog", None),
    ("games_epic.json", "epic", None),
    ("games_psn.json", "psn", None),
    ("games_amazon.json", "amazon", None),
    ("games_xbox.json", "xbox", None),
    ("games_battlenet.json", "battlenet", None),
    ("games_ubisoft.json", "ubisoft", None),
    ("games_nintendo.json", "nintendo", None),
    ("games_humble.json", "humble", None),
    ("games_itch.json", "itch", _itch_is_videogame),
    ("games_ea.json", "ea", None),
    *WISHLIST_STORE_FILES,
]


class PersonalDataError(Exception):
    """Existing personal.json could not be read; overrides are unknown."""


def load_steam_match_overrides() -> dict[str, int | str]:
    """Per-game Steam match overrides from data/personal.json."""
    path = personal_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as exc:
        raise PersonalDataError(type(exc).__name__) from exc
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PersonalDataError(type(exc).__name__) from exc
    if not isinstance(doc, dict):
        raise PersonalDataError("invalid document")
    personal = doc.get("personal", {})
    if not isinstance(personal, dict):
        raise PersonalDataError("invalid personal data")
    out: dict[str, int | str] = {}
    for key, rec in personal.items():
        if not isinstance(rec, dict):
            continue
        raw = rec.get("steam_match_override")
        if raw in (None, ""):
            continue
        if raw == "none" or raw == 0 or raw == "0":
            out[str(key)] = "none"
            continue
        try:
            appid = int(raw)
        except (TypeError, ValueError):
            continue
        if appid > 0:
            out[str(key)] = appid
    return out


def _row_steam_appid(g: dict) -> int | None:
    """Steam app id a store fetcher already embedded (skips store search when present)."""
    raw = g.get("humble_steam_app_id") or g.get("steam_app_id") or g.get("steam_appid")
    if raw is None or raw == "":
        return None
    try:
        return int(raw) or None
    except (TypeError, ValueError):
        return None


def load_mapping() -> dict:
    path = mapping_file()
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def _applied_overrides(mapping: dict) -> dict:
    section = mapping.get(OVERRIDES_SECTION)
    if not isinstance(section, dict):
        section = {}
        mapping[OVERRIDES_SECTION] = section
    return section


def resolve_row_appid(g: dict, key: str, mapping: dict, overrides: dict) -> int | None:
    """Steam app id for a row: override, then recorded match, then row/embedded ids."""
    override = overrides.get(key)
    if isinstance(override, int):
        return override
    if override == "none":
        return None
    for raw in (mapping.get(key), g.get("steam_appid")):
        try:
            appid = int(raw)
        except (TypeError, ValueError):
            continue
        if appid > 0:
            return appid
    return _row_steam_appid(g)


PROTONDB_FIELDS = (
    "protondb_tier",
    "protondb_confidence",
    "protondb_report_count",
    "protondb_score",
    "protondb_trending_tier",
    "protondb_appid",
)


def clear_steam_match(g: dict, *, previous_appid=None) -> None:
    """Undo everything a Steam match wrote on the row (reviews, appid, Steam-filled fields, art)."""
    clear_steam_filled_fields(g, previous_appid=previous_appid)
    clear_review_fields(g)
    for key in PROTONDB_FIELDS:
        g.pop(key, None)
    if g.get("image_source") in ("steam_search", "steam_search_upgrade"):
        g["header_image"] = None
        g["library_image"] = None
        g["image_source"] = None
    # Cover enricher drops its negative-cache entries for this row on its next run.
    g["steam_cover_reset"] = True


def save_mapping(mapping: dict) -> None:
    if not mapping.get(OVERRIDES_SECTION):
        mapping.pop(OVERRIDES_SECTION, None)
    mapping["fetched_at"] = datetime.now(UTC).isoformat()
    path = mapping_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_write_text(path, json.dumps(mapping, indent=2, ensure_ascii=False))


def steam_search(name: str) -> int | None:
    """Return the most likely Steam appid for a game title, or None when Steam has no match.

    Raises SearchFailed when the search itself failed, so callers never cache a
    transient error (429, offline) as "no Steam match".
    """
    time.sleep(SEARCH_DELAY_SEC)
    try:
        r = requests.get(
            SEARCH_URL,
            params={"term": name, "l": "english", "cc": "us"},
            headers=HEADERS,
            timeout=15,
        )
        if r.status_code != 200:
            snippet = (r.text or "")[:120].replace("\n", " ")
            print(
                f"  HTTP {r.status_code} for {r.url}: {snippet}",
                flush=True,
            )
            raise SearchFailed(f"HTTP {r.status_code}")
        items = r.json().get("items") or []
    except SearchFailed:
        raise
    except Exception as e:
        print(f"  search error for {name!r}: {type(e).__name__}", flush=True)
        raise SearchFailed(type(e).__name__) from e
    if not items:
        return None
    return pick_appid(items, name)


def search_appid(name: str) -> tuple[int | None, int]:
    """Search the raw title, then cleaned variants. Returns (appid, searches made)."""
    appid = steam_search(name)
    searches = 1
    if appid:
        return appid, searches
    for term in search_title_variants(name):
        appid = steam_search(term)
        searches += 1
        if appid:
            return appid, searches
    return None, searches


def steam_appids_by_id() -> set[int]:
    try:
        data = json.loads(catalog_file(Path("games_steam.json")).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    return {g["id"] for g in data.get("games", [])}


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Backfill Steam review fields on non-Steam library JSON.")
    parser.add_argument(
        "--stores",
        nargs="+",
        choices=[row[1] for row in STORE_FILES],
        metavar="STORE",
        help="Only process these stores (default: all). Example: --stores nintendo wishlist_psn",
    )
    parser.add_argument(
        "--retry-misses",
        action="store_true",
        help='Re-attempt rows previously cached as "no Steam app match" (appid 0).',
    )
    parser.add_argument(
        "--refresh-empty",
        action="store_true",
        help=(
            "Re-fetch Steam review summaries for rows that have a mapped appid "
            "but steam_review_percent is still null (skips store search)."
        ),
    )
    parser.add_argument(
        "--refresh-stale",
        type=int,
        default=REFRESH_BATCH,
        metavar="N",
        help=(
            "Also re-fetch up to N scored rows whose review data is older than 30 days, "
            f"oldest first (default {REFRESH_BATCH}; 0 disables)."
        ),
    )
    args = parser.parse_args()
    configure_stdout()
    t0 = started("enrich_steam_reviews")
    stale_budget = max(0, args.refresh_stale)
    stats = RunStats()

    store_files = STORE_FILES
    if args.stores:
        wanted = set(args.stores)
        store_files = [row for row in STORE_FILES if row[1] in wanted]

    load_dotenv()
    api_key = resolve_env("STEAM_API_KEY", provider="steam") or ""
    steam_id = resolve_env("STEAM_ID", provider="steam") or ""
    if not api_key or not steam_id:
        print(
            "  Steam library not connected — using public Store search + review API only.",
            flush=True,
        )
    steam = SteamClient(api_key=api_key, steam_id=steam_id)
    mapping = load_mapping()
    try:
        overrides = load_steam_match_overrides()
    except PersonalDataError as exc:
        stats.error(
            f"Could not read personal data ({exc}); Steam review enrichment stopped "
            "and existing matches were kept."
        )
        return stats.finish("enrich_steam_reviews", t0, exit_code=1)
    hb = HeartbeatTimer(45.0)

    files_left = sum(1 for rel_name, _s, _f in store_files if catalog_file(Path(rel_name)).exists())
    search_failures = 0
    searches_since_save = 0

    for filename, store, row_filter in store_files:
        rel = Path(filename)
        path = catalog_file(rel)
        if not path.exists():
            continue
        files_left -= 1
        data = json.loads(path.read_text(encoding="utf-8"))
        games = data.get("games", [])
        eligible = [g for g in games if row_filter is None or row_filter(g)]
        print(f"\n=== {filename} ({len(eligible)} eligible / {len(games)} rows) ===", flush=True)
        moved = migrate_legacy_wishlist_keys(mapping, store, eligible)
        if moved:
            print(f"  moved {moved} legacy wishlist map keys", flush=True)
        hb.reset()
        updated = 0
        searched = 0
        for i, g in enumerate(games, 1):
            hb.tick_progress(i, len(games), f"reviews {filename}", f"{updated} updated")
            if row_filter is not None and not row_filter(g):
                continue
            key = steam_map_key(store, g)
            override = overrides.get(key)
            applied = _applied_overrides(mapping)
            # The catalog row survives review-cache loss and cloud restore.
            prior = g.get(APPLIED_OVERRIDE_FIELD)
            if prior is None:
                prior = applied.get(key)
            previous_appid = g.get("steam_appid") or g.get("steam_tags_appid") or mapping.get(key)
            if override is None and prior is not None:
                # The override was removed: forget the forced match and re-match automatically.
                clear_steam_match(g, previous_appid=previous_appid)
                g.pop(APPLIED_OVERRIDE_FIELD, None)
                mapping.pop(key, None)
                applied.pop(key, None)
                updated += 1
                stats.ok += 1
            elif override == "none":
                if prior != "none" or g.get("steam_review_percent") is not None or g.get("steam_appid"):
                    clear_steam_match(g, previous_appid=previous_appid)
                    updated += 1
                    stats.ok += 1
                mapping[key] = 0
                applied[key] = "none"
                g[APPLIED_OVERRIDE_FIELD] = "none"
                continue
            elif isinstance(override, int):
                if g.get("steam_appid") != override or (prior is not None and prior != override):
                    clear_steam_match(g, previous_appid=previous_appid)
                mapping[key] = override
                applied[key] = override
                g[APPLIED_OVERRIDE_FIELD] = override
            # Rows that already have reviews still need steam_appid for Steam capsules.
            if g.get("steam_review_percent") is not None:
                if not g.get("steam_appid"):
                    cached = mapping.get(key)
                    if cached and cached != 0:
                        try:
                            g["steam_appid"] = int(cached)
                            updated += 1
                            stats.ok += 1
                        except (TypeError, ValueError):
                            pass
                continue
            cached_appid = mapping.get(key)

            if cached_appid == 0 and not args.retry_misses:
                continue
            if cached_appid == 0 and args.retry_misses:
                del mapping[key]
                cached_appid = None
            appid: int | None = cached_appid

            if isinstance(override, int):
                appid = override
            if appid is None:
                if args.refresh_empty:
                    continue
                direct = _row_steam_appid(g)
                if direct:
                    appid = direct
                    mapping[key] = direct
                if appid is None:
                    if search_failures >= MAX_SEARCH_FAILURES:
                        continue
                    try:
                        appid, n_searches = search_appid(g["name"])
                    except SearchFailed:
                        # Not a "no match": leave the row unmapped so a later run retries it.
                        search_failures += 1
                        searched += 1
                        searches_since_save += 1
                        if search_failures == MAX_SEARCH_FAILURES:
                            stats.warn("Steam search keeps failing; skipping the rest of the searches this run")
                        continue
                    search_failures = 0
                    searched += n_searches
                    searches_since_save += n_searches
                    mapping[key] = appid if appid else 0
                if searches_since_save >= 10:
                    searches_since_save = 0
                    # Catalog first: a crash must not drop an override marker while
                    # the row still carries the withdrawn match.
                    data["game_count"] = len(games)
                    write_catalog_text(rel, json.dumps(data, indent=2, ensure_ascii=False))
                    save_mapping(mapping)
                    print(
                        f"  [{i}/{len(games)}] searched {searched}, {updated} updated so far",
                        flush=True,
                    )
            if not appid:
                continue

            try:
                reviews = steam.get_review_summary(appid, refresh=args.refresh_empty)
            except Exception as e:
                # Exception type only: request errors can echo the URL, which carries the API key.
                stats.warn(f"reviews error for {g['name']} ({appid}): {type(e).__name__}")
                continue
            recorded_match = g.get("steam_appid") or g.get("steam_tags_appid")
            if recorded_match and str(recorded_match) != str(int(appid)):
                # Remove data from the earlier match before writing the new one,
                # whether or not the new match has a review score.
                clear_steam_match(g, previous_appid=recorded_match)
            if not apply_review_summary(g, reviews):
                # The match is still valid when Steam has no review score yet.
                if g.get("steam_appid") != int(appid):
                    g["steam_appid"] = int(appid)
                    updated += 1
                    stats.ok += 1
                continue
            g["steam_appid"] = int(appid)
            updated += 1
            stats.ok += 1
            if updated % 25 == 0:
                print(
                    f"  [{i}/{len(games)}] {updated} updated so far "
                    f"({g['name']} -> {reviews['percent_positive']}%)",
                    flush=True,
                )
                data["game_count"] = len(games)
                write_catalog_text(rel, json.dumps(data, indent=2, ensure_ascii=False))
                save_mapping(mapping)

        refreshed = 0
        if stale_budget > 0:

            def refresh_appid(r: dict, _store: str = store) -> int | None:
                return resolve_row_appid(r, steam_map_key(_store, r), mapping, overrides)

            # Fair share: later files (wishlists) are not starved by earlier ones;
            # whatever a file leaves unused rolls over to the next.
            share = max(1, -(-stale_budget // (files_left + 1)))
            for g in stalest_rows(eligible, refresh_appid, limit=share):
                stale_budget -= 1
                hb.tick_progress(refreshed, len(eligible), f"refresh {filename}", g.get("name", "")[:40])
                try:
                    reviews = steam.get_review_summary(int(refresh_appid(g)))
                except Exception as e:
                    stats.warn(f"review refresh error for {g.get('name')}: {type(e).__name__}")
                    mark_review_checked(g)
                    continue
                if apply_review_summary(g, reviews):
                    refreshed += 1
                else:
                    mark_review_checked(g)
            if refreshed:
                print(f"  refreshed {refreshed} stale review scores", flush=True)

        data["game_count"] = len(games)
        write_catalog_text(rel, json.dumps(data, indent=2, ensure_ascii=False))
        print(f"  updated {updated} rows in {filename}", flush=True)
        save_mapping(mapping)

    save_mapping(mapping)
    return stats.finish("enrich_steam_reviews", t0, exit_code=0, extra=f"{stats.ok} rows")


if __name__ == "__main__":
    raise SystemExit(main())
