#!/usr/bin/env python3
"""Backfill header/library images for non-Steam rows via Steam store search."""

import argparse
import json
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

import requests
from dotenv import load_dotenv

from auth.url_hosts import host_matches
from clients.itch_game import itch_is_videogame as _itch_is_videogame
from fetchers._base import catalog_file, configure_stdout, write_catalog_text
from fetchers._progress import HeartbeatTimer, RunStats, started
from shared.profile_paths import cache_json_path
from shared.safe_write import safe_write_text
from shared.steam_match import legacy_wishlist_map_key, pick_appid, steam_map_key

load_dotenv()

SEARCH_URL = "https://store.steampowered.com/api/storesearch/"
HEADERS = {"User-Agent": "Mozilla/5.0 backlog/1.0"}
SEARCH_DELAY = 0.4
WORKERS = 4
HEARTBEAT_EVERY = 25


def meta_file() -> Path:
    return cache_json_path("cross_store_images_meta.json")

STORE_FILES: list[tuple[Path, str, Callable[[dict], bool] | None]] = [
    (Path("games_gog.json"), "gog", None),
    (Path("games_psn.json"), "psn", None),
    (Path("games_epic.json"), "epic", None),
    (Path("games_amazon.json"), "amazon", None),
    (Path("games_xbox.json"), "xbox", None),
    (Path("games_battlenet.json"), "battlenet", None),
    (Path("games_ubisoft.json"), "ubisoft", None),
    (Path("games_nintendo.json"), "nintendo", None),
    (Path("games_humble.json"), "humble", None),
    (Path("games_itch.json"), "itch", _itch_is_videogame),
    (Path("games_ea.json"), "ea", None),
    (Path("games_wishlist.json"), "wishlist", None),
    (Path("games_wishlist_gog.json"), "wishlist", None),
    (Path("games_wishlist_epic.json"), "wishlist", None),
    (Path("games_wishlist_psn.json"), "wishlist", None),
    (Path("games_wishlist_ubisoft.json"), "wishlist", None),
    (Path("games_wishlist_xbox.json"), "wishlist", None),
    (Path("games_wishlist_nintendo.json"), "wishlist", None),
    (Path("games_wishlist_humble.json"), "wishlist", None),
]


def steam_search_appid(name: str) -> int | None:
    time.sleep(SEARCH_DELAY)
    try:
        r = requests.get(
            SEARCH_URL,
            params={"term": name, "l": "english", "cc": "US"},
            headers=HEADERS,
            timeout=15,
        )
        if r.status_code != 200:
            snippet = (r.text or "")[:120].replace("\n", " ")
            print(
                f"  HTTP {r.status_code} for {r.url}: {snippet}",
                flush=True,
            )
            return None
        items = r.json().get("items") or []
    except Exception as exc:
        print(f"  search failed for {name!r}: {exc}", flush=True)
        return None
    if not items:
        return None
    # Shared matcher: exact normalized match, else a guarded close-enough
    # fallback that rejects sequels/spin-offs. Previously this returned
    # items[0] blindly, which assigned the wrong cover for ambiguous names.
    return pick_appid(items, name)


def image_urls(appid: int) -> tuple[str, str]:
    base = "https://cdn.akamai.steamstatic.com/steam/apps"
    return (
        f"{base}/{appid}/header.jpg",
        f"{base}/{appid}/library_600x900_2x.jpg",
    )


def image_url_ok(url: str) -> bool:
    """True only when the Steam CDN actually serves an image at ``url``.

    Steam returns a 200-less ``text/html`` 404 stub for apps whose store art
    isn't published yet (coming-soon / unreleased titles such as wishlist
    pre-orders). Writing those steamstatic URLs blind made the enricher claim
    success while the row rendered a broken/blank cover — so verify before use.
    """
    if not url:
        return False
    try:
        r = requests.get(url, headers=HEADERS, timeout=10, stream=True)
        try:
            ctype = (r.headers.get("Content-Type") or "").lower()
            return r.status_code == 200 and ctype.startswith("image")
        finally:
            r.close()
    except Exception:
        return False


def needs_images(g: dict) -> bool:
    lib = g.get("library_image") or ""
    hdr = g.get("header_image") or ""
    if not lib and not hdr:
        return True
    if lib.endswith(".eprt") or hdr.endswith(".eprt"):
        return True
    return False


def is_steamstatic_url(url: str) -> bool:
    return host_matches(url or "", "steamstatic.com")


def is_gog_padding_or_soft_cover(url: str) -> bool:
    """GOG Galaxy padding / soft banner URLs that benefit from Steam capsules."""
    u = url or ""
    return (
        "glx_bg_top_padding" in u
        or "namespace=gamesdb_glx_vertical_cover" in u
        or "_glx_vertical_cover" in u
    )


def row_has_gog_soft_cover(g: dict) -> bool:
    lib = g.get("library_image") or ""
    hdr = g.get("header_image") or ""
    return is_gog_padding_or_soft_cover(lib) or is_gog_padding_or_soft_cover(hdr)


def needs_lowres_upgrade(g: dict) -> bool:
    """Non-steamstatic covers (incl. GOG padding banners) should try Steam CDN."""
    if g.get("image_source") in ("steam_search", "steam_search_upgrade"):
        return False
    lib = g.get("library_image") or ""
    hdr = g.get("header_image") or ""
    if not lib and not hdr:
        return False
    if lib.endswith(".eprt") or hdr.endswith(".eprt"):
        return False
    if is_steamstatic_url(lib) or is_steamstatic_url(hdr):
        return False
    # Explicit: mangled GOG padding always qualifies (also covered by non-steam above).
    if row_has_gog_soft_cover(g):
        return True
    return True


def load_steam_review_map() -> dict:
    """Appid map from enrich_steam_reviews (gog:id -> appid)."""
    path = cache_json_path("steam_review_map.json")
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _match_store(rel: Path, store: str) -> str:
    """Specific wishlist store (wishlist_gog, ...) used by the Steam match map."""
    if store == "wishlist" and rel.name.startswith("games_wishlist_"):
        return rel.stem.removeprefix("games_")
    return store


def _positive(raw) -> int | None:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


_COVER_APP_RE = re.compile(r"/steam/apps/(\d+)/")


def _cover_appid(g: dict) -> int | None:
    if g.get("image_source") not in ("steam_search", "steam_search_upgrade"):
        return None
    for field in ("header_image", "library_image"):
        url = g.get(field) or ""
        if is_steamstatic_url(url):
            m = _COVER_APP_RE.search(url)
            if m:
                return int(m.group(1))
    return None


def mapped_steam_appid(store: str, g: dict, review_map: dict) -> int | None:
    key = steam_map_key(store, g)
    cached = review_map.get(key)
    if cached is None:
        legacy = legacy_wishlist_map_key(store, g)
        if legacy is not None:
            cached = review_map.get(legacy)
    applied = review_map.get("__overrides")
    override = g.get("steam_applied_override")
    if override is None and isinstance(applied, dict):
        override = applied.get(key)
    if override == "none":
        return 0
    forced = _positive(override)
    if forced:
        return forced
    raw = g.get("steam_appid")
    if raw is not None and raw != "":
        try:
            n = int(raw)
            if n > 0:
                return n
        except (TypeError, ValueError):
            pass
    if cached == 0:
        return 0
    if cached:
        try:
            return int(cached)
        except (TypeError, ValueError):
            return None
    return None


def is_steam_search_steamstatic(g: dict) -> bool:
    """A row already enriched from Steam search with a steamstatic image.

    These can hold a dead 404 URL when the matched app was unreleased at
    enrich time; we revalidate them once (cached) so stale broken covers heal.
    """
    if g.get("image_source") not in ("steam_search", "steam_search_upgrade"):
        return False
    lib = g.get("library_image") or ""
    hdr = g.get("header_image") or ""
    return is_steamstatic_url(lib) or is_steamstatic_url(hdr)


def should_process(g: dict, *, upgrade_lowres: bool) -> bool:
    if needs_images(g):
        return True
    # GOG soft/padding/vertical covers always try Steam capsules (no flag needed).
    if row_has_gog_soft_cover(g) and g.get("image_source") not in (
        "steam_search",
        "steam_search_upgrade",
    ):
        return True
    if upgrade_lowres and needs_lowres_upgrade(g):
        return True
    if is_steam_search_steamstatic(g):
        return True
    return False


def load_meta() -> dict:
    path = meta_file()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--retry-misses",
        action="store_true",
        help="Re-search Steam for rows previously cached as having no Steam match.",
    )
    parser.add_argument(
        "--upgrade-lowres",
        action="store_true",
        help="Re-source native-store art (non-steamstatic URLs) to sharper Steam CDN images.",
    )
    args = parser.parse_args()
    configure_stdout()

    t0 = started("enrich_cross_store_images")
    stats = RunStats()
    updated = 0
    hb = HeartbeatTimer(25.0)
    meta = load_meta()
    # Persistent "this row exists on (store, id) but has no Steam match" set
    # so a re-click doesn't waste a Steam search hit on Hearthstone again.
    no_steam_match: set[str] = set(meta.get("no_steam_match", []))
    lowres_checked: set[str] = set(meta.get("lowres_checked", []))
    # Rows whose existing steam_search steamstatic cover we've confirmed is live
    # (HTTP 200 image). Skips re-checking the same good URL every run.
    steam_validated: set[str] = set(meta.get("steam_validated", []))
    if args.retry_misses:
        print(f"--retry-misses: clearing {len(no_steam_match)} cached non-matches", flush=True)
        no_steam_match.clear()
        print(f"--retry-misses: clearing {len(lowres_checked)} cached low-res checks", flush=True)
        lowres_checked.clear()
        print(f"--retry-misses: clearing {len(steam_validated)} cached cover validations", flush=True)
        steam_validated.clear()
    review_map = load_steam_review_map()
    cache_lock = Lock()
    raw_matches = meta.get("cover_matches")
    cover_matches: dict[str, int] = dict(raw_matches) if isinstance(raw_matches, dict) else {}
    caches = (no_steam_match, lowres_checked, steam_validated)

    steam_wishlist_ids: set[str] = set()
    steam_wishlist = catalog_file(Path("games_wishlist.json"))
    if steam_wishlist.exists():
        try:
            sw = json.loads(steam_wishlist.read_text(encoding="utf-8"))
            steam_wishlist_ids = {
                f"wishlist:{g.get('id')}" for g in sw.get("games", []) if isinstance(g, dict)
            }
        except (OSError, ValueError, AttributeError):
            pass

    def process(g: dict, store: str) -> dict | None:
        missing = needs_images(g)
        gog_soft = row_has_gog_soft_cover(g) and g.get("image_source") not in (
            "steam_search",
            "steam_search_upgrade",
        )
        upgrading = gog_soft or (args.upgrade_lowres and needs_lowres_upgrade(g))
        revalidating = not missing and not upgrading and is_steam_search_steamstatic(g)
        if not missing and not upgrading and not revalidating:
            return None
        key = steam_map_key(store, g)
        with cache_lock:
            if key in no_steam_match:
                return None
            if upgrading and key in lowres_checked:
                return None
            if revalidating and key in steam_validated:
                return None

        # Heal stale rows: a previously written steam_search cover may now be a
        # dead 404 (matched while the app was unreleased). Confirm it still
        # serves an image; if so cache it, else clear it so the broken cover
        # stops rendering and the row can re-enrich later.
        if revalidating:
            if image_url_ok(g.get("library_image") or ""):
                with cache_lock:
                    steam_validated.add(key)
                return None
            cleared = dict(g)
            cleared["header_image"] = None
            cleared["library_image"] = None
            cleared["steam_appid"] = None
            cleared["image_source"] = None
            with cache_lock:
                no_steam_match.add(key)
            return cleared

        appid = mapped_steam_appid(store, g, review_map)
        if appid == 0:
            # Reviews recorded an explicit "no Steam match". Do not search again.
            return None
        if not appid:
            appid = steam_search_appid(g.get("name", ""))
        if not appid:
            with cache_lock:
                no_steam_match.add(key)
                if upgrading:
                    lowres_checked.add(key)
            return None
        header, library = image_urls(appid)
        # Only assign art that the CDN actually serves. Unreleased / coming-soon
        # apps resolve to a Steam appid but 404 on their image URLs, which used
        # to be written blindly and rendered as a blank cover.
        if not image_url_ok(library):
            with cache_lock:
                no_steam_match.add(key)
                if upgrading:
                    lowres_checked.add(key)
            return None
        g = dict(g)
        g["header_image"] = header
        g["library_image"] = library
        g["steam_appid"] = appid
        g["image_source"] = "steam_search_upgrade" if upgrading and not missing else "steam_search"
        with cache_lock:
            if upgrading:
                lowres_checked.add(key)
            steam_validated.add(key)
        return g

    def save_meta() -> None:
        meta = meta_file()
        meta.parent.mkdir(parents=True, exist_ok=True)
        safe_write_text(
            meta,
            json.dumps(
                {
                    "fetched_at": datetime.now(UTC).isoformat(),
                    "last_updated": updated,
                    "no_steam_match": sorted(no_steam_match),
                    "lowres_checked": sorted(lowres_checked),
                    "steam_validated": sorted(steam_validated),
                    "cover_matches": dict(sorted(cover_matches.items())),
                },
                indent=2,
            ),
        )

    for rel, store, row_filter in STORE_FILES:
        path = catalog_file(rel)
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        games = data.get("games", [])
        store = _match_store(rel, store)
        eligible = [g for g in games if row_filter is None or row_filter(g)]
        prechanged = False
        reset_requested = False
        for g in eligible:
            key = steam_map_key(store, g)
            legacy = legacy_wishlist_map_key(store, g)
            desired = mapped_steam_appid(store, g, review_map)
            invalidate = bool(g.pop("steam_cover_reset", False))
            if invalidate:
                prechanged = True
                reset_requested = True
            if legacy is not None:
                migrated = False
                for cache in caches:
                    if legacy in cache:
                        migrated = True
                        if legacy not in steam_wishlist_ids:
                            cache.discard(legacy)
                        cache.add(key)
                if migrated and desired:
                    # The old key could not see this row's recorded Steam match.
                    no_steam_match.discard(key)
                    lowres_checked.discard(key)

            if key in cover_matches and cover_matches[key] != (desired or 0):
                invalidate = True
            cover_app = _cover_appid(g)
            if cover_app is not None and desired is not None and cover_app != desired:
                g["header_image"] = None
                g["library_image"] = None
                g["image_source"] = None
                invalidate = True
                prechanged = True
            if invalidate:
                for cache in caches:
                    cache.discard(key)
            if desired is not None or key in cover_matches:
                cover_matches[key] = desired or 0

        def save_catalog() -> None:
            # Persist cache invalidation before acknowledging the reset in the
            # catalog. Repeating an invalidation after a crash is safe.
            if reset_requested:
                save_meta()
            write_catalog_text(rel, json.dumps(data, indent=2, ensure_ascii=False))

        todo = [g for g in eligible if should_process(g, upgrade_lowres=args.upgrade_lowres)]
        if not todo:
            print(f"{path.name}: nothing to enrich", flush=True)
            if prechanged:
                save_catalog()
            continue
        skip_cached = sum(
            1 for g in todo
            if steam_map_key(store, g) in no_steam_match
            or (
                (
                    row_has_gog_soft_cover(g)
                    or (args.upgrade_lowres and needs_lowres_upgrade(g))
                )
                and steam_map_key(store, g) in lowres_checked
            )
        )
        fresh = len(todo) - skip_cached
        if fresh == 0:
            print(
                f"{path.name}: {len(todo)} need cover but all are cached as "
                f"\"no Steam match\" — skipping (use --retry-misses to retry).",
                flush=True,
            )
            if prechanged:
                save_catalog()
            continue
        print(
            f"{path.name}: enriching {fresh} games"
            f" ({skip_cached} skipped from cached non-matches)...",
            flush=True,
        )
        by_id = {g["id"]: g for g in games}
        completed = 0
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futures = {ex.submit(process, g, store): g["id"] for g in todo}
            for fut in as_completed(futures):
                gid = futures[fut]
                completed += 1
                if completed % 25 == 0:
                    hb.tick(f"{path.name}: {completed}/{len(todo)} covers — still working")
                try:
                    new_g = fut.result()
                except Exception as e:
                    stats.warn(f"{gid}: {e}")
                    continue
                if new_g:
                    by_id[gid] = new_g
                    updated += 1
                    stats.ok += 1
                    print(f"  + {new_g.get('name', gid)}", flush=True)
        data["games"] = list(by_id.values())
        save_catalog()

    save_meta()
    print(
        f"\nUpdated {updated} games with Steam CDN images. "
        f"{len(no_steam_match)} rows cached as \"no Steam match\".",
        flush=True,
    )
    return stats.finish(
        "enrich_cross_store_images",
        t0,
        exit_code=0,
        extra=f"{updated} images",
    )


if __name__ == "__main__":
    raise SystemExit(main())
