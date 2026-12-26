#!/usr/bin/env python3
"""Fetch Steam wishlist into games_wishlist.json."""

import argparse
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

from auth import mark_invalid, resolve_env
from clients.hltb_client import HltbClient
from clients.steam_client import SteamClient
from clients.steam_metadata import apply_wishlist_app_details, backfill_from_cached_details, enrichment_from_appdetails
from clients.steam_prices import fetch_steam_prices
from fetchers._base import (
    STEAM_CREDENTIALS_HINT,
    add_allow_empty_arg,
    add_only_new_arg,
    add_refresh_arg,
    apply_fx_before_wishlist_write,
    configure_stdout,
    live_wishlist_price_usable,
    load_existing_games,
    overlay_wishlist_prices,
    preserve_wishlist_prices,
    refuse_drift_result,
    refuse_empty_result,
    write_catalog_text,
)
from fetchers._progress import EXIT_CODE_AUTH, HeartbeatTimer, RunStats, run_with_heartbeat, started
from shared.money import format_price, normalize_currency_code
from shared.review_freshness import apply_review_summary, mark_review_checked, stalest_rows

GAMES_WISHLIST_JSON = Path("games_wishlist.json")
HLTB_DELAY_SEC = 1.0
_STEAM_PLACEHOLDER_NAME_RE = re.compile(r"^Steam \d+$")
_PLACEHOLDER_NAME_RATIO_MAX = 0.5


def _steam_wishlist_price_fields(data: dict | None) -> dict:
    """Native Steam price fields from appdetails ``data``. Missing overview is unusable."""
    blank = {
        "price": None,
        "price_initial": None,
        "discount_percent": None,
        "currency": None,
    }
    if not isinstance(data, dict):
        return blank
    price_block = data.get("price_overview") or {}
    if not isinstance(price_block, dict) or not price_block:
        if data.get("is_free"):
            return {
                "price": "Free",
                "price_initial": None,
                "discount_percent": None,
                "currency": None,
            }
        return blank
    currency = normalize_currency_code(price_block.get("currency"))
    final = _steam_cents_to_amount(price_block.get("final"))
    initial = _steam_cents_to_amount(price_block.get("initial"))
    return {
        "price": format_price(final, currency),
        "price_initial": format_price(initial, currency),
        "discount_percent": price_block.get("discount_percent"),
        "currency": currency,
    }


def _steam_cents_to_amount(raw) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        return float(raw) / 100.0
    except (TypeError, ValueError):
        return None


def steam_placeholder_name_ratio(games: list[dict]) -> float:
    if not games:
        return 0.0
    hits = sum(
        1 for g in games if _STEAM_PLACEHOLDER_NAME_RE.match(str(g.get("name") or ""))
    )
    return hits / len(games)


def refuse_wishlist_placeholder_collapse(
    games: list[dict],
    *,
    allow_drift: bool,
    output_path: Path,
) -> int | None:
    """Refuse when titles collapsed to Steam {appid} stubs at similar catalog size."""
    if allow_drift or not games:
        return None
    ratio = steam_placeholder_name_ratio(games)
    if ratio <= _PLACEHOLDER_NAME_RATIO_MAX:
        return None
    # Only refuse when count is still "similar" (drift guard would miss quality collapse).
    drift = refuse_drift_result(
        games,
        label="Steam wishlist placeholder check",
        allow_drift=False,
        output_path=output_path,
        threshold=_PLACEHOLDER_NAME_RATIO_MAX,
    )
    if drift is not None:
        return drift
    print(
        f"ERROR: Steam wishlist write refused — {ratio:.0%} of titles are "
        f"'Steam {{appid}}' placeholders (limit {_PLACEHOLDER_NAME_RATIO_MAX:.0%}) "
        "while the row count stayed similar.\n"
        "Store details likely failed. Re-run with --allow-drift if intentional.",
        file=sys.stderr,
        flush=True,
    )
    return 3


def fetch_wishlist_items(api_key: str, steam_id: str) -> list[dict]:
    url = "https://api.steampowered.com/IWishlistService/GetWishlist/v1/"
    params = {"key": api_key, "steamid": steam_id}
    resp = requests.get(url, params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    items = data.get("response", {}).get("items", [])
    if not items:
        # Some accounts return items at top level
        items = data.get("response", {}).get("wishlist", []) or []
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch Steam wishlist")
    parser.add_argument("--skip-hltb", action="store_true")
    add_only_new_arg(parser)
    add_refresh_arg(parser)
    add_allow_empty_arg(parser)
    args = parser.parse_args()
    configure_stdout()
    t0 = started("fetch_wishlist")
    stats = RunStats()
    load_dotenv()
    api_key = resolve_env("STEAM_API_KEY", provider="steam")
    steam_id = resolve_env("STEAM_ID", provider="steam")
    if not api_key or not steam_id:
        stats.error(STEAM_CREDENTIALS_HINT)
        return stats.finish("fetch_wishlist", t0, exit_code=1)

    print("Fetching Steam wishlist...", flush=True)
    try:
        items = run_with_heartbeat(
            lambda: fetch_wishlist_items(api_key, steam_id),
            "Steam wishlist API",
        )
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code in (401, 403):
            mark_invalid("steam", error=STEAM_CREDENTIALS_HINT)
            stats.error(STEAM_CREDENTIALS_HINT)
            return stats.finish("fetch_wishlist", t0, exit_code=EXIT_CODE_AUTH)
        stats.error(f"Wishlist API error: {e}")
        stats.error("Ensure your Steam profile and wishlist are public.")
        return stats.finish("fetch_wishlist", t0, exit_code=1)

    empty_exit = refuse_empty_result(
        items,
        label="Steam wishlist",
        allow_empty=args.allow_empty,
        output_path=GAMES_WISHLIST_JSON,
    )
    if empty_exit is not None:
        return stats.finish("fetch_wishlist", t0, exit_code=empty_exit)

    print(f"Found {len(items)} wishlist items.", flush=True)
    steam = SteamClient(api_key, steam_id)
    hltb = HltbClient()
    existing = load_existing_games(GAMES_WISHLIST_JSON)
    games_out: list[dict] = []

    stale_review_ids: set[str] = set()
    if args.only_new:
        wanted_ids = {str(item.get("appid") or item.get("app_id") or "") for item in items}
        stale_review_ids = {
            str(r.get("appid") or r.get("id"))
            for r in stalest_rows(
                (r for r in existing.values() if str(r.get("appid") or r.get("id")) in wanted_ids),
                lambda r: r.get("appid") or r.get("id"),
                include_unscored=True,
            )
        }

    batch_prices: dict[int, dict] = {}
    if args.only_new and not args.refresh:
        cached_ids = []
        for item in items:
            appid = int(item.get("appid") or item.get("app_id") or 0)
            if appid and str(appid) in existing:
                cached_ids.append(appid)
        if cached_ids:
            batch_prices = fetch_steam_prices(steam, cached_ids)

    loop_hb = HeartbeatTimer(interval=25.0)
    for i, item in enumerate(items, 1):
        appid = int(item.get("appid") or item.get("app_id") or 0)
        if not appid:
            loop_hb.tick_progress(i, len(items), "Steam wishlist", "skip")
            continue
        if args.only_new and not args.refresh and str(appid) in existing:
            cached_row = backfill_from_cached_details(
                dict(existing[str(appid)]), steam.cached_app_details(appid)
            )
            if str(appid) in stale_review_ids:
                # Scores freeze at first fetch otherwise: a game wishlisted before
                # release would never get one.
                try:
                    apply_review_summary(cached_row, steam.get_review_summary(appid))
                except Exception:
                    mark_review_checked(cached_row)
                    print("  Review refresh warning: kept the cached score", flush=True)
            try:
                fresh = steam.refresh_catalog_app_details(appid)
                cached_row = apply_wishlist_app_details(
                    cached_row,
                    fresh if isinstance(fresh, dict) else None,
                    lambda: steam.cached_app_details(appid),
                )
            except Exception as e:
                print(f"  details warning: {e}", flush=True)
            try:
                data = batch_prices.get(appid)
                if data == {}:
                    metadata = steam.cached_app_details(appid)
                    if isinstance(metadata, dict) and metadata.get("is_free"):
                        data = {"is_free": True}
                cached_row = overlay_wishlist_prices(
                    cached_row, _steam_wishlist_price_fields(data if isinstance(data, dict) else None)
                )
            except Exception as e:
                print(f"  price overlay warning: {e}", flush=True)
            games_out.append(cached_row)
            loop_hb.tick_progress(i, len(items), "Steam wishlist", "cached")
            continue
        print(f"[{i}/{len(items)}] appid {appid}", flush=True)
        loop_hb.reset()

        details = None
        try:
            details = steam.get_app_details(appid, refresh=args.refresh)
        except Exception as e:
            print(f"  details warning: {e}", flush=True)

        data = (details or {}).get("data") if details else None
        if data and data.get("type") != "game":
            loop_hb.tick_progress(i, len(items), "Steam wishlist", "non-game")
            continue

        name = str((data or {}).get("name") or "").strip()
        existing_row = existing.get(str(appid))
        if not name:
            # Preserve a prior good row; never invent "Steam {appid}" placeholders.
            if existing_row:
                games_out.append(existing_row)
                loop_hb.tick_progress(i, len(items), "Steam wishlist", "cached-details")
            else:
                loop_hb.tick_progress(i, len(items), "Steam wishlist", "no-details")
            continue

        reviews = None
        try:
            reviews = steam.get_review_summary(appid)
        except Exception:
            pass

        hltb_data = None
        if not args.skip_hltb:
            try:
                time.sleep(HLTB_DELAY_SEC)
                hltb_data = hltb.lookup(name)
            except Exception as e:
                print(f"  HLTB warning: {e}", flush=True)

        price_fields = _steam_wishlist_price_fields(data if isinstance(data, dict) else None)
        categories = (data or {}).get("categories") or []
        category_names = {str(c.get("description") or "").strip().lower() for c in categories}
        coop_online = "online co-op" in category_names or "lan co-op" in category_names
        coop_local = "shared/split screen co-op" in category_names
        row = {
            "store": "wishlist",
            "id": appid,
            "appid": appid,
            "name": name,
            "wishlist_priority": item.get("priority"),
            "wishlist_added": item.get("date_added"),
            "playtime_minutes": 0,
            "last_played": None,
            "header_image": (data or {}).get("header_image")
            or f"https://cdn.akamai.steamstatic.com/steam/apps/{appid}/header.jpg",
            "library_image": f"https://cdn.akamai.steamstatic.com/steam/apps/{appid}/library_600x900_2x.jpg",
            "release_date": ((data or {}).get("release_date") or {}).get("date") or None,
            "release_coming_soon": bool(((data or {}).get("release_date") or {}).get("coming_soon")),
            "genres": [g["description"] for g in (data or {}).get("genres", [])],
            "tags": [c["description"] for c in categories[:16]],
            "coop_online": coop_online,
            "coop_local": coop_local,
            "steam_review_percent": reviews.get("percent_positive") if reviews else None,
            "steam_review_count": reviews.get("total_reviews") if reviews else None,
            "steam_review_desc": reviews.get("review_score_desc") if reviews else None,
            "steam_reviews_fetched_at": reviews.get("fetched_at") if reviews else None,
            "metacritic_score": enrichment_from_appdetails(data)["metacritic_score"],
            "hltb_main_hours": hltb_data.get("hltb_main_hours") if hltb_data else None,
            "hltb_main_extra_hours": hltb_data.get("hltb_main_extra_hours") if hltb_data else None,
            "hltb_completionist_hours": hltb_data.get("hltb_completionist_hours") if hltb_data else None,
            "hltb_match_confidence": hltb_data.get("hltb_match_confidence") if hltb_data else None,
            "hltb_name": hltb_data.get("hltb_name") if hltb_data else None,
            "store_url": f"https://store.steampowered.com/app/{appid}/",
            "type": "game",
            "price": price_fields["price"],
            "price_initial": price_fields["price_initial"],
            "discount_percent": price_fields["discount_percent"],
            "currency": price_fields["currency"],
        }
        if existing_row and not live_wishlist_price_usable(row):
            row = preserve_wishlist_prices(row, existing_row)
        games_out.append(row)
        loop_hb.tick_progress(i, len(items), "Steam wishlist", name[:40])

    empty_exit = refuse_empty_result(
        games_out,
        label="Steam wishlist rows",
        allow_empty=args.allow_empty,
        output_path=GAMES_WISHLIST_JSON,
    )
    if empty_exit is not None:
        return stats.finish("fetch_wishlist", t0, exit_code=empty_exit)
    drift_exit = refuse_drift_result(
        games_out,
        label="Steam wishlist rows",
        allow_drift=args.allow_drift,
        output_path=GAMES_WISHLIST_JSON,
    )
    if drift_exit is not None:
        return stats.finish("fetch_wishlist", t0, exit_code=drift_exit)
    placeholder_exit = refuse_wishlist_placeholder_collapse(
        games_out,
        allow_drift=args.allow_drift,
        output_path=GAMES_WISHLIST_JSON,
    )
    if placeholder_exit is not None:
        return stats.finish("fetch_wishlist", t0, exit_code=placeholder_exit)

    payload = {
        "fetched_at": datetime.now(UTC).isoformat(),
        "store": "wishlist",
        "game_count": len(games_out),
        "games": sorted(games_out, key=lambda g: str(g.get("name") or "").lower()),
    }
    apply_fx_before_wishlist_write(payload)
    write_catalog_text(GAMES_WISHLIST_JSON, json.dumps(payload, indent=2, ensure_ascii=False))
    print(f"\nWrote {len(games_out)} games to {GAMES_WISHLIST_JSON}.", flush=True)
    stats.ok = len(games_out)
    return stats.finish("fetch_wishlist", t0, exit_code=0, extra=f"{len(games_out)} games")


if __name__ == "__main__":
    raise SystemExit(main())
