#!/usr/bin/env python3
"""Fetch EA App library via live EA Desktop Juno token + Juno GraphQL."""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from dotenv import load_dotenv

from auth import mark_invalid, resolve_env
from auth.manager import (
    connection_generation,
    ea_connection_guard,
    is_local_provider_disabled,
    mark_connected_if_enabled,
)
from auth.secrets import get_provider_blob
from clients.ea_client import (
    EA_PLAY_OWNERSHIP,
    REAL_OWNERSHIP,
    XGP_ONLY,
    EaAuthError,
    EaCaptureError,
    EaClient,
)
from clients.ea_session import (
    EaDesktopNotRunningError,
    extract_ea_desktop_token,
    is_ea_token_fresh,
    juno_account_key,
)
from clients.hltb_client import HltbClient
from fetchers._authoritative import EA
from fetchers._base import (
    add_allow_empty_arg,
    add_no_carry_arg,
    add_only_new_arg,
    apply_carry_forward,
    catalog_file,
    configure_stdout,
    merge_cached_row,
    pending_personal_lock,
    refuse_drift_result,
    refuse_empty_result,
    row_key_by_id,
    write_catalog_guarded,
)
from fetchers._progress import (
    EXIT_CODE_AUTH,
    HeartbeatTimer,
    RunStats,
    phase,
    run_with_heartbeat,
    started,
)
from shared.raw_dumps import profile_raw_dump_path

GAMES_EA_JSON = Path("games_ea.json")
EA_RAW_DUMP = profile_raw_dump_path("ea_raw.json")
HLTB_DELAY_SEC = 1.0

_TM_CHARS = "".maketrans({"®": "", "™": "", "©": ""})


def fetch_debug_json() -> Path:
    from shared.profile_paths import profile_cache_dir

    return profile_cache_dir() / "ea" / "fetch_debug.json"


def _clean_name(raw: str) -> str:
    return " ".join((raw or "").translate(_TM_CHARS).split()).strip()


def _product_dict(item: dict[str, Any]) -> dict[str, Any]:
    prod = item.get("product")
    return prod if isinstance(prod, dict) else {}


def _ea_connected() -> bool:
    """True when EA is opted in / connected on the active profile."""
    if is_local_provider_disabled("ea"):
        return False
    blob = get_provider_blob("ea")
    return bool(blob.get("enabled") or blob.get("status") in ("connected", "expired"))


_SAFE_DEBUG_KEYS = frozenset({
    "token_source",
    "memory_scan",
    "memory_scan_error",
    "stored_token_expired",
    "raw_item_count",
    "graphql_error",
    "account_mismatch",
})
_MEMORY_SCAN_SAFE_KEYS = (
    "processes_seen",
    "opened_any",
    "candidates_valid",
    "selected_pid",
    "selected_exe",
    "ttl_hours",
)


def _write_fetch_debug(debug: dict[str, Any]) -> None:
    """Persist non-secret fetch diagnostics only (never bearer tokens)."""
    safe: dict[str, Any] = {}
    for key, val in (debug or {}).items():
        if key not in _SAFE_DEBUG_KEYS:
            continue
        if key == "memory_scan" and isinstance(val, dict):
            safe[key] = {k: val.get(k) for k in _MEMORY_SCAN_SAFE_KEYS if k in val}
            continue
        if isinstance(val, str) and val.count(".") == 2 and len(val) > 40:
            continue
        safe[key] = val
    path = fetch_debug_json()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(safe, indent=2, ensure_ascii=False), encoding="utf-8")


_run_generation: str | None = None


def _generation_kwargs() -> dict[str, str]:
    return {} if _run_generation is None else {"generation": _run_generation}


def _connection_changed() -> bool:
    if _run_generation is None:
        return False
    blob = get_provider_blob("ea")
    return bool(blob.get("disabled")) or connection_generation(blob) != _run_generation


def _resolve_juno_token(debug: dict[str, Any] | None = None) -> tuple[str, str, dict[str, Any]]:
    """Return ``(token, token_source, debug_info)``.

    1. Prefer scanning live ``EADesktop.exe`` / ``EABackgroundService.exe`` memory so every
       run while EA Desktop is open refreshes the ~3-day cached token.
    2. If EA Desktop is closed (or mid-startup), fall back to a non-expired cached
       ``EA_BEARER_TOKEN`` from the profile's encrypted store.

    ``debug`` is filled in place so callers keep the diagnostics when lookup raises.
    """
    if debug is None:
        debug = {}
    debug["token_source"] = None
    scan_error: Exception | None = None

    try:
        live_token, scan_diag = extract_ea_desktop_token()
        debug["memory_scan"] = {k: scan_diag.get(k) for k in _MEMORY_SCAN_SAFE_KEYS if k in scan_diag}
        debug["token_source"] = "ea_desktop_memory"

        live_account = juno_account_key(live_token) or ""
        stored_account = str(get_provider_blob("ea").get("EA_JUNO_SUB") or "").strip()
        if stored_account and live_account and stored_account != live_account:
            debug["account_mismatch"] = True
            raise EaAuthError(
                "EA Desktop is signed into a different account than this profile. "
                "Open Connections → EA App → Connect to rebind, or sign back into the original "
                "account in the EA App."
            )
        # Skip credential restore if the user disconnected mid-refresh.
        mark_connected_if_enabled(
            "ea",
            {"EA_BEARER_TOKEN": live_token, "enabled": "1"},
            extra={"EA_JUNO_SUB": live_account} if live_account else None,
            **_generation_kwargs(),
        )
        return live_token, "ea_desktop_memory", debug
    except EaDesktopNotRunningError as exc:
        # Subclass of EaAuthError - must not use the generic re-raise below.
        scan_error = exc
        debug["memory_scan_error"] = str(exc)
    except EaCaptureError as exc:
        scan_error = exc
        debug["memory_scan_error"] = str(exc)
    except EaAuthError:
        # Account mismatch (and similar) must not fall through to a stale cache.
        raise

    stored = (resolve_env("EA_BEARER_TOKEN", provider="ea") or "").strip()
    if stored and is_ea_token_fresh(stored):
        debug["token_source"] = "stored_cache"
        return stored, "stored_cache", debug

    if stored:
        debug["stored_token_expired"] = True
        raise EaAuthError(
            "Cached EA App token has expired and EA Desktop is not running with an active sign-in. "
            "Launch the EA App on this PC, make sure you are signed in, and click Refresh."
        )

    if isinstance(scan_error, EaCaptureError):
        raise scan_error
    if isinstance(scan_error, EaDesktopNotRunningError):
        raise scan_error
    raise EaAuthError(
        str(scan_error)
        if scan_error
        else "Launch the EA App on this PC, sign in, and click Refresh."
    )


def _ownership_methods(item: dict[str, Any]) -> set[str]:
    product = _product_dict(item)
    gpu = product.get("gameProductUser") if isinstance(product.get("gameProductUser"), dict) else {}
    methods = gpu.get("ownershipMethods") or []
    return {str(m) for m in methods if m}


def _should_include(item: dict[str, Any]) -> bool:
    product = _product_dict(item)
    if not product:
        return False
    base = product.get("baseItem") if isinstance(product.get("baseItem"), dict) else {}
    if base.get("isLauncher"):
        return False
    game_type = str(base.get("gameType") or "").upper()
    if game_type and game_type not in ("GAME", "BASE_GAME", "FULL_GAME", ""):
        if game_type in ("DEMO", "TRIAL", "TOOL", "LAUNCHER"):
            return False
    methods = _ownership_methods(item)
    if methods and methods <= XGP_ONLY:
        return False
    name = _clean_name(str(product.get("name") or ""))
    return bool(name)


def _tags_for(item: dict[str, Any]) -> list[str]:
    methods = _ownership_methods(item)
    tags: list[str] = []
    if methods & EA_PLAY_OWNERSHIP and not (methods & REAL_OWNERSHIP):
        tags.append("ea_play")
    sf = str(item.get("_queried_storefront") or "").upper()
    if sf == "STEAM":
        tags.append("steam_linked")
    elif sf == "EPIC":
        tags.append("epic_linked")
    return tags


def _store_url(item: dict[str, Any], name: str) -> str:
    product = _product_dict(item)
    slug = product.get("gameSlug")
    if isinstance(slug, str) and slug.strip():
        return f"https://www.ea.com/games/{quote(slug.strip(), safe='')}"
    return f"https://www.ea.com/search?q={quote(name)}"


def _row_id(item: dict[str, Any]) -> str:
    offer = item.get("originOfferId") or item.get("id")
    if offer:
        return str(offer)
    product = _product_dict(item)
    pid = product.get("id")
    if pid:
        return str(pid)
    return "ea-unknown"


def _storefront_rank(item: dict[str, Any]) -> int:
    sf = str(item.get("_queried_storefront") or "").upper()
    if sf == "EA":
        return 3
    if sf in ("STEAM", "EPIC"):
        return 2
    return 1


def _dedupe_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate offers across storefronts, preferring native EA storefront rows on collision."""
    seen: dict[str, dict[str, Any]] = {}
    for item in items:
        key = _row_id(item).lower()
        prev = seen.get(key)
        if prev is None or _storefront_rank(item) > _storefront_rank(prev):
            seen[key] = item
    return list(seen.values())


def load_existing() -> dict[str, dict[str, Any]]:
    if not catalog_file(GAMES_EA_JSON).exists():
        return {}
    data = json.loads(catalog_file(GAMES_EA_JSON).read_text(encoding="utf-8"))
    return {str(g["id"]): g for g in data.get("games", []) if isinstance(g, dict) and "id" in g}


def _build_row(
    item: dict[str, Any],
    *,
    hltb: dict[str, Any] | None,
    play_by_slug: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    product = _product_dict(item)
    name = _clean_name(str(product.get("name") or "")) or "Unknown EA title"
    rid = _row_id(item)
    slug = product.get("gameSlug")
    play = play_by_slug.get(slug) if isinstance(slug, str) else None
    playtime_minutes = None
    last_played = None
    if isinstance(play, dict):
        secs = play.get("totalPlayTimeSeconds")
        if isinstance(secs, (int, float)) and secs > 0:
            playtime_minutes = int(secs // 60)
        last_end = play.get("lastSessionEndDate")
        last_played = last_end if isinstance(last_end, str) and last_end.strip() else None

    row: dict[str, Any] = {
        "store": "ea",
        "id": rid,
        "ea_id": rid,
        "ea_offer_id": str(item.get("originOfferId") or rid),
        "ea_game_slug": slug if isinstance(slug, str) else None,
        "name": name,
        "playtime_minutes": playtime_minutes,
        "last_played": last_played,
        "header_image": None,
        "library_image": None,
        "release_date": None,
        "genres": [],
        "tags": _tags_for(item),
        "steam_review_percent": None,
        "steam_review_count": None,
        "steam_review_desc": None,
        "hltb_main_hours": None,
        "hltb_main_extra_hours": None,
        "hltb_completionist_hours": None,
        "hltb_match_confidence": None,
        "hltb_name": None,
        "store_url": _store_url(item, name),
        "type": "game",
        "price": None,
        "price_initial": None,
        "discount_percent": None,
        "currency": None,
    }
    if hltb:
        row.update(
            {
                "hltb_main_hours": hltb.get("hltb_main_hours"),
                "hltb_main_extra_hours": hltb.get("hltb_main_extra_hours"),
                "hltb_completionist_hours": hltb.get("hltb_completionist_hours"),
                "hltb_match_confidence": hltb.get("hltb_match_confidence"),
                "hltb_name": hltb.get("hltb_name"),
            }
        )
    return row


def main() -> int:
    global _run_generation
    launched = os.environ.get("BAKLOG_EA_CONNECTION_GENERATION")
    _run_generation = (
        launched if launched is not None else connection_generation(get_provider_blob("ea"))
    )
    try:
        return _main()
    finally:
        _run_generation = None


def _main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Fetch EA App library via EA Desktop Juno GraphQL")
    add_allow_empty_arg(parser)
    add_no_carry_arg(parser)
    add_only_new_arg(parser)
    parser.add_argument("--skip-hltb", action="store_true")
    parser.add_argument("--dump-raw", action="store_true")
    parser.add_argument("--headed", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--dump-debug",
        action="store_true",
        help=f"Write token/fetch diagnostics to {fetch_debug_json()}",
    )
    args = parser.parse_args()
    configure_stdout()
    t0 = started("fetch_ea")
    stats = RunStats()

    if not _ea_connected():
        stats.error(
            "EA App is not connected for this profile. Open Connections → EA App → Connect "
            "(with the EA App running and signed in on this PC)."
        )
        return stats.finish("fetch_ea", t0, exit_code=1)

    def _changed_exit() -> int:
        stats.error("EA App connection changed during this refresh. Refresh the EA App library again.")
        return stats.finish("fetch_ea", t0, exit_code=1)

    _dbg: dict[str, Any] = {}
    try:
        token, token_source, _dbg = run_with_heartbeat(
            lambda: _resolve_juno_token(_dbg),
            "EA Desktop token lookup",
        )
    except (EaDesktopNotRunningError, EaCaptureError) as exc:
        if args.dump_debug and _dbg:
            _write_fetch_debug(_dbg)
        stats.error(str(exc))
        return stats.finish("fetch_ea", t0, exit_code=1)
    except EaAuthError as exc:
        if _connection_changed():
            return _changed_exit()
        if args.dump_debug and _dbg:
            _write_fetch_debug(_dbg)
        mark_invalid("ea", error=str(exc), **_generation_kwargs())
        stats.error(str(exc))
        return stats.finish("fetch_ea", t0, exit_code=EXIT_CODE_AUTH)

    try:
        client = EaClient(token)
        raw_items = run_with_heartbeat(
            client.get_owned_games,
            "EA owned games (Juno GraphQL)",
        )
        if args.dump_debug:
            _dbg["raw_item_count"] = len(raw_items)
            _write_fetch_debug(_dbg)
    except EaAuthError as exc:
        if _connection_changed():
            return _changed_exit()
        if args.dump_debug:
            _dbg["graphql_error"] = str(exc)
            _write_fetch_debug(_dbg)
        msg_low = str(exc).lower()
        if "unauthorized" in msg_low or "expired" in msg_low or "not authenticated" in msg_low:
            mark_invalid("ea", error=str(exc), **_generation_kwargs())
            stats.error(str(exc))
            return stats.finish("fetch_ea", t0, exit_code=EXIT_CODE_AUTH)
        if token_source == "ea_desktop_memory":
            source_label = "live EA Desktop"
        elif token_source == "stored_cache":
            source_label = "cached token"
        else:
            source_label = "EA session"
        stats.error(f"EA GraphQL request failed ({source_label}): {exc}")
        return stats.finish("fetch_ea", t0, exit_code=1)
    except Exception as exc:  # noqa: BLE001
        stats.error(f"EA GraphQL transport error: {exc}")
        return stats.finish("fetch_ea", t0, exit_code=1)

    if _connection_changed():
        return _changed_exit()

    items = [i for i in raw_items if _should_include(i)]
    deduped = _dedupe_items(items)
    if token_source == "ea_desktop_memory":
        source_label = "live EA Desktop"
    elif token_source == "stored_cache":
        source_label = "cached token"
    else:
        source_label = "EA session"
    print(
        f"Found {len(deduped)} EA titles (from {len(raw_items)} Juno rows via {source_label}).",
        flush=True,
    )

    if args.dump_raw:
        EA_RAW_DUMP.parent.mkdir(parents=True, exist_ok=True)
        EA_RAW_DUMP.write_text(
            json.dumps({"items": raw_items, "filtered": deduped}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"Wrote raw dump to {EA_RAW_DUMP}.", flush=True)

    empty_exit = refuse_empty_result(
        deduped,
        label="EA library",
        allow_empty=args.allow_empty,
        output_path=GAMES_EA_JSON,
    )
    if empty_exit is not None:
        stats.error(
            "No EA games returned. Confirm you own PC titles on this EA account (EA, Steam, or Epic), "
            "or pass --allow-empty if this account genuinely owns 0 titles."
        )
        return stats.finish("fetch_ea", t0, exit_code=empty_exit)

    slugs = [
        slug
        for item in deduped
        if isinstance((slug := _product_dict(item).get("gameSlug")), str) and slug.strip()
    ]
    play_by_slug: dict[str, dict[str, Any]] = {}
    if slugs:
        try:
            play_rows = run_with_heartbeat(
                lambda: client.get_play_times(sorted(set(slugs))),
                "EA play times",
            )
            for pt in play_rows:
                s = pt.get("gameSlug")
                if isinstance(s, str) and s:
                    play_by_slug[s] = pt
        except Exception as exc:  # noqa: BLE001
            print(f"  Play-time warning: {exc}", flush=True)

    hltb_client = HltbClient()
    existing = load_existing()
    games_out: list[dict[str, Any]] = []

    def _sort_key(row: dict[str, Any]) -> str:
        return _clean_name(str(_product_dict(row).get("name") or "")).lower()

    phase(f"EA library ({len(deduped)} titles)")
    loop_hb = HeartbeatTimer(interval=25.0)
    for i, item in enumerate(sorted(deduped, key=_sort_key), 1):
        name = _clean_name(str(_product_dict(item).get("name") or ""))
        loop_hb.tick_progress(i, len(deduped), "EA library", name[:40])
        cached = existing.get(_row_id(item))

        hltb = None
        hltb_updated = False
        skip_row_hltb = args.skip_hltb or (
            args.only_new and cached is not None and cached.get("hltb_main_hours") is not None
        )
        if not skip_row_hltb:
            try:
                time.sleep(HLTB_DELAY_SEC)
                hltb = hltb_client.lookup(name)
                hltb_updated = bool(hltb)
            except Exception as exc:  # noqa: BLE001
                print(f"  HLTB warning: {exc}", flush=True)

        row = _build_row(item, hltb=hltb, play_by_slug=play_by_slug)
        games_out.append(
            merge_cached_row(row, cached, authoritative=EA, hltb_updated=hltb_updated)
        )

    drift_exit = refuse_drift_result(
        games_out,
        label="EA library rows",
        allow_drift=args.allow_drift,
        output_path=GAMES_EA_JSON,
    )
    if drift_exit is not None:
        return stats.finish("fetch_ea", t0, exit_code=drift_exit)

    games_out = apply_carry_forward(
        games_out,
        existing,
        key_fn=row_key_by_id,
        no_carry=args.no_carry,
    )

    payload = {
        "fetched_at": datetime.now(UTC).isoformat(),
        "store": "ea",
        "game_count": len(games_out),
        "games": sorted(games_out, key=lambda g: g["name"].lower()),
    }
    # Personal saves take the personal lock before resetting the secrets cache.
    with pending_personal_lock(), ea_connection_guard(_run_generation or "") as current:
        if not current:
            return _changed_exit()
        refused = write_catalog_guarded(
            GAMES_EA_JSON,
            json.dumps(payload, indent=2, ensure_ascii=False),
            count=games_out,
            label="EA library",
            allow_empty=args.allow_empty,
            allow_drift=True,  # fresh-count drift already checked above
        )
        if refused:
            return stats.finish("fetch_ea", t0, exit_code=refused)

        # Do not restore credentials if the user disconnected while this run was in flight.
        mark_connected_if_enabled(
            "ea", {"EA_BEARER_TOKEN": token, "enabled": "1"}, **_generation_kwargs()
        )
    print(f"\nWrote {len(games_out)} games to {GAMES_EA_JSON}.", flush=True)
    stats.ok = len(games_out)
    return stats.finish("fetch_ea", t0, exit_code=0, extra=f"{len(games_out)} games")


if __name__ == "__main__":
    raise SystemExit(main())