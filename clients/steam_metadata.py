"""Shared helpers for deriving normalized metadata from a Steam appdetails payload.

A Steam ``appdetails`` ``data`` blob contains a lot of useful structured data
(categories, genres, metacritic, controller support, release date, achievement
totals). This module centralizes how we project that blob into the fields the
dashboard actually consumes, so:

  - ``fetch_games.py`` and ``enrich_steam_tags.py`` agree on coop classification.
  - Non-Steam libraries can be enriched from the same Steam appid mapping that
    ``enrich_steam_reviews.py`` already maintains.

Nothing in here makes network calls; pass in an already-loaded payload.
"""

from __future__ import annotations

# Category descriptions returned by store.steampowered.com/api/appdetails.
# A bare "Co-op" (no flavor) is intentionally left out — we'd rather report
# (False, False) than guess wrong about online vs split-screen.
_ONLINE_COOP_CATEGORIES = {"online co-op", "lan co-op"}
_LOCAL_COOP_CATEGORIES = {"shared/split screen co-op"}


def coop_flags_from_categories(categories: list[dict] | None) -> tuple[bool, bool]:
    """Return (coop_online, coop_local) by scanning Steam category descriptions.

    LAN Co-op is folded into ``coop_online`` because the dashboard's
    "online co-op" filter is really "multi-machine co-op" — LAN counts.
    """
    if not categories:
        return (False, False)
    names = {str(c.get("description") or "").strip().lower() for c in categories}
    online = bool(names & _ONLINE_COOP_CATEGORIES)
    local = bool(names & _LOCAL_COOP_CATEGORIES)
    return (online, local)


def _string_list(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        text = str(item).strip() if item is not None else ""
        if text:
            out.append(text)
    return out


def early_access_from_appdetails(details: dict | None) -> bool:
    """True when Steam marks the title as Early Access or coming soon."""
    if not details:
        return False
    release = details.get("release_date") or {}
    if release.get("coming_soon") is True:
        return True
    for g in details.get("genres") or []:
        if not isinstance(g, dict):
            continue
        desc = str(g.get("description") or "").strip().lower()
        if "early access" in desc:
            return True
    return False


def enrichment_from_appdetails(details: dict | None) -> dict:
    """Project a Steam ``appdetails`` ``data`` payload into a normalized dict.

    All fields are returned, even when None / empty / False, so callers can use
    a single shape regardless of how much Steam knows about the title.

    Returned keys:
      coop_online           bool
      coop_local            bool
      genres                list[str]
      release_date          str | None
      metacritic_score      int | None
      developers            list[str]
      publishers            list[str]
      controller_support    str | None
      early_access          bool
    """
    empty = {
        "coop_online": False,
        "coop_local": False,
        "genres": [],
        "release_date": None,
        "metacritic_score": None,
        "developers": [],
        "publishers": [],
        "controller_support": None,
        "early_access": False,
    }
    if not details:
        return empty

    coop_online, coop_local = coop_flags_from_categories(details.get("categories"))

    genres_raw = details.get("genres") or []
    genres: list[str] = []
    for g in genres_raw:
        if not isinstance(g, dict):
            continue
        desc = g.get("description")
        if not desc:
            continue
        desc_str = str(desc).strip()
        if desc_str:
            genres.append(desc_str)

    release_date = (details.get("release_date") or {}).get("date") or None
    if isinstance(release_date, str):
        release_date = release_date.strip() or None

    metacritic = details.get("metacritic") or {}
    score = metacritic.get("score") if isinstance(metacritic, dict) else None
    if score is not None:
        try:
            score = int(score)
        except (TypeError, ValueError):
            score = None

    controller = details.get("controller_support")
    if controller is not None:
        controller = str(controller).strip() or None

    return {
        "coop_online": coop_online,
        "coop_local": coop_local,
        "genres": genres,
        "release_date": release_date,
        "metacritic_score": score,
        "developers": _string_list(details.get("developers")),
        "publishers": _string_list(details.get("publishers")),
        "controller_support": controller,
        "early_access": early_access_from_appdetails(details),
    }


# Per-store rule set for what enrich_steam_tags is allowed to write.
#
# Steam owns coop_online / coop_local for non-Steam rows — no other fetcher
# produces them. Genres and release_date can come from the store APIs, so we
# only fill those when the row is missing the value.
ALWAYS_WRITE_FIELDS: frozenset[str] = frozenset({
    "coop_online",
    "coop_local",
})

# Fields where we only write when the row is missing the value. Stores that
# already populate these win.
FILL_IF_MISSING_FIELDS: frozenset[str] = frozenset({
    "genres",
    "release_date",
    "metacritic_score",
    "developers",
    "publishers",
    "controller_support",
    "early_access",
})


def _is_empty(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return False


# Provenance written by enrich_steam_tags so a wrong Steam match can be undone
# without wiping values a store fetcher supplied.
STEAM_TAGS_APPID_FIELD = "steam_tags_appid"
STEAM_FILLED_FIELDS_FIELD = "steam_filled_fields"
LEGACY_STORE_FIELDS_FIELD = "steam_legacy_store_fields"


def record_legacy_store_fields(out: dict, fresh: dict, cached: dict | None, keys) -> None:
    """Remember values a store refresh supplied before a legacy row was migrated."""
    if not cached or cached.get("store") == "steam" or out.get("store") == "steam":
        return
    if cached.get(STEAM_TAGS_APPID_FIELD) is not None or out.get(STEAM_TAGS_APPID_FIELD) is not None:
        return
    previous = cached.get(LEGACY_STORE_FIELDS_FIELD)
    owned = dict(previous) if isinstance(previous, dict) else {}
    for key in keys:
        if key not in FILL_IF_MISSING_FIELDS or key == "metacritic_score":
            continue
        value = fresh.get(key)
        if (
            not _is_empty(value)
            and value is not False
            and key not in (fresh.get(STEAM_FILLED_FIELDS_FIELD) or [])
            and out.get(key) == value
        ):
            owned[key] = value
    if owned:
        out[LEGACY_STORE_FIELDS_FIELD] = owned


def record_steam_fill(row: dict, before: dict, appid: int) -> None:
    """Remember which fill-if-missing fields Steam (not the store) populated."""
    same_match = row.get(STEAM_TAGS_APPID_FIELD) == appid
    filled = set(row.get(STEAM_FILLED_FIELDS_FIELD) or []) if same_match else set()
    for key in FILL_IF_MISSING_FIELDS:
        if _is_empty(before.get(key)) and not _is_empty(row.get(key)):
            filled.add(key)
    row[STEAM_TAGS_APPID_FIELD] = appid
    row.pop(LEGACY_STORE_FIELDS_FIELD, None)
    if filled:
        row[STEAM_FILLED_FIELDS_FIELD] = sorted(filled)


def drop_steam_fill_provenance(row: dict, keys) -> None:
    """The store supplied these fields itself; Steam no longer owns them."""
    filled = row.get(STEAM_FILLED_FIELDS_FIELD)
    if not filled:
        return
    removed = set(keys)
    kept = [key for key in filled if key not in removed]
    if kept:
        row[STEAM_FILLED_FIELDS_FIELD] = kept
    else:
        row.pop(STEAM_FILLED_FIELDS_FIELD, None)


_NINTENDO_SOURCES = {
    "genres": "nintendo_genres",
    "release_date": "nintendo_release_date",
    "publishers": "nintendo_publisher",
    "developers": "nintendo_developer",
}


def nintendo_owns(row: dict, key: str) -> bool:
    source = _NINTENDO_SOURCES.get(key)
    return bool(source and row.get("nintendo_nsuid") and row.get(source))


def _positive_appid(raw) -> int | None:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def legacy_steam_appid(row: dict, fallback=None) -> int | None:
    """Previous Steam match of a row written before provenance tracking."""
    for raw in (row.get("steam_appid"), fallback):
        appid = _positive_appid(raw)
        if appid:
            return appid
    return None


def cached_steam_details(appid: int | None) -> dict | None:
    """Read previously cached app details without making a network request."""
    if not appid:
        return None
    import json

    from shared.profile_paths import profile_cache_dir

    path = profile_cache_dir() / "steam" / "appdetails" / f"{int(appid)}.json"
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(cached, dict) or not cached.get("success"):
        return None
    data = cached.get("data")
    return data if isinstance(data, dict) and data else None


def migrate_legacy_steam_fill(row: dict, appid: int | None, details: dict | None = None) -> None:
    """Infer provenance for v0.9.36 rows from the previous match's cached details.

    A populated field equal to what that Steam app supplied is attributed to
    Steam. Different values, and values Nintendo supplied, stay store-owned.
    """
    if row.get(STEAM_TAGS_APPID_FIELD) is not None or not appid:
        return
    if row.get("store") == "steam":
        return
    if not isinstance(details, dict) or not details:
        details = cached_steam_details(appid)
    if not details:
        return
    try:
        enrichment = enrichment_from_appdetails(details)
    except (AttributeError, TypeError):
        return
    filled = set(row.get(STEAM_FILLED_FIELDS_FIELD) or [])
    store_fields = row.pop(LEGACY_STORE_FIELDS_FIELD, None)
    if not isinstance(store_fields, dict):
        store_fields = {}
    for key in FILL_IF_MISSING_FIELDS:
        value = row.get(key)
        if _is_empty(value) or nintendo_owns(row, key):
            continue
        if key in store_fields and store_fields[key] == value:
            filled.discard(key)
            continue
        if value == enrichment.get(key):
            filled.add(key)
    row[STEAM_TAGS_APPID_FIELD] = int(appid)
    if filled:
        row[STEAM_FILLED_FIELDS_FIELD] = sorted(filled)
    elif store_fields:
        row.pop(STEAM_FILLED_FIELDS_FIELD, None)


def clear_steam_filled_fields(row: dict, *, previous_appid=None) -> None:
    """Drop values Steam filled for an earlier (now wrong) match.

    Metacritic only ever comes from Steam for non-Steam rows, so it is cleared
    even for rows that predate the provenance fields.
    """
    if row.get(STEAM_TAGS_APPID_FIELD) is None:
        migrate_legacy_steam_fill(row, legacy_steam_appid(row, previous_appid))
    if row.get(STEAM_TAGS_APPID_FIELD) is not None or row.get("store") != "steam":
        # Co-op flags on non-Steam rows only ever come from Steam, including
        # legacy rows whose previous app details are no longer cached.
        for key in ALWAYS_WRITE_FIELDS:
            row.pop(key, None)
    cleared = set(row.get("steam_cleared_fields") or [])
    for key in row.get(STEAM_FILLED_FIELDS_FIELD) or []:
        if key in FILL_IF_MISSING_FIELDS:
            if key in row:
                cleared.add(key)
            row.pop(key, None)
    if "metacritic_score" in row:
        cleared.add("metacritic_score")
    row.pop("metacritic_score", None)
    row.pop(STEAM_FILLED_FIELDS_FIELD, None)
    row.pop(STEAM_TAGS_APPID_FIELD, None)
    row.pop(LEGACY_STORE_FIELDS_FIELD, None)
    if cleared:
        # Lets a cloud restore distinguish cleared metadata from fields that
        # another copy never populated, even if the same app is matched again.
        row["steam_cleared_fields"] = sorted(cleared)


def apply_enrichment_to_row(row: dict, enrichment: dict) -> dict:
    """Merge a normalized enrichment dict onto a library row.

    Mutates and returns ``row``. Empty/None values from ``enrichment`` never
    overwrite an existing populated field, even for ALWAYS_WRITE fields —
    a missing Steam value shouldn't clobber good data.
    """
    for key in ALWAYS_WRITE_FIELDS:
        if key not in enrichment:
            continue
        new_val = enrichment[key]
        # Don't clobber a populated field with None/empty.
        if _is_empty(new_val) and not _is_empty(row.get(key)):
            continue
        row[key] = new_val

    for key in FILL_IF_MISSING_FIELDS:
        if key not in enrichment:
            continue
        if not _is_empty(row.get(key)):
            continue
        new_val = enrichment[key]
        if _is_empty(new_val):
            continue
        row[key] = new_val

    return row


def backfill_from_cached_details(row: dict, details: dict | None) -> dict:
    """Fill appdetails-derived fields a cached row predates (e.g. metacritic_score).

    Only empty fields are written, so store and enricher values always win.
    """
    if not isinstance(details, dict) or not details:
        return row
    enrichment = enrichment_from_appdetails(details)
    return apply_enrichment_to_row(
        row, {k: v for k, v in enrichment.items() if k in FILL_IF_MISSING_FIELDS}
    )

def is_full_appdetails(details: dict | None) -> bool:
    """Distinguish full store metadata from a price-only response."""
    if not isinstance(details, dict) or not details:
        return False
    return any(k in details for k in ("genres", "categories", "release_date", "developers", "metacritic"))


def apply_refreshed_steam_details(row: dict, details: dict | None) -> dict:
    """Apply newly fetched details to a native Steam library or wishlist row."""
    if not is_full_appdetails(details):
        return row
    assert details is not None
    enrichment = enrichment_from_appdetails(details)
    for key, value in enrichment.items():
        if key in ("early_access", "coop_online", "coop_local"):
            if key == "early_access" and ("genres" in details or "release_date" in details):
                row[key] = bool(value)
            elif key != "early_access" and "categories" in details:
                row[key] = bool(value)
            continue
        if not _is_empty(value):
            row[key] = value
    categories = details.get("categories")
    if isinstance(categories, list):
        tags = [c.get("description") for c in categories[:16] if isinstance(c, dict) and c.get("description")]
        if tags:
            row["tags"] = tags
    release = details.get("release_date")
    if row.get("store") == "wishlist" and isinstance(release, dict):
        row["release_coming_soon"] = bool(release.get("coming_soon"))
    return row


def apply_wishlist_app_details(row: dict, data: dict | None, cached) -> dict:
    """Apply returned Steam wishlist metadata, falling back to full cached details."""
    row.setdefault("store", "wishlist")
    if data is None:
        # No successful refresh: retained details may only fill missing fields.
        return backfill_from_cached_details(row, cached())
    details = data if is_full_appdetails(data) else cached()
    return apply_refreshed_steam_details(row, details)


def refresh_steam_filled_fields(row: dict, details: dict) -> None:
    """Update fields an earlier run of the same Steam match filled on a non-Steam row."""
    enrichment = enrichment_from_appdetails(details)
    for key in row.get(STEAM_FILLED_FIELDS_FIELD) or []:
        if key not in FILL_IF_MISSING_FIELDS or key not in enrichment or nintendo_owns(row, key):
            continue
        value = enrichment[key]
        if key == "early_access":
            if "genres" in details or "release_date" in details:
                row[key] = bool(value)
        elif not _is_empty(value):
            row[key] = value
