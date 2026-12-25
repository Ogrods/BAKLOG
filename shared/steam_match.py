"""Shared Steam title matching helpers (storesearch selection, giveaway title cleanup).

Sync pair: strip_giveaway_decorations ↔ js/claim-card.js stripClaimTitleDecorations
"""

from __future__ import annotations

import re

from shared.wishlist_keys import wishlist_lookup_key

_STEAM_APP_URL = re.compile(
    r"store\.steampowered\.com/app/(?P<appid>\d+)",
    re.IGNORECASE,
)

_NUMBER_TOKENS = re.compile(r"\b(\d+)\b")

_SPINOFF_MARKERS = re.compile(
    r"\b(director|artbook|soundtrack|wallpaper|dlc|upgrade|deluxe|bundle|pack|skin|ost"
    r"|ascended|relaunched|reloaded)\b"
)


def strip_giveaway_decorations(title: str) -> str:
    """Strip giveaway/store boilerplate from auto-sourced claim titles."""
    t = str(title or "").strip()
    if not t:
        return t
    t = re.sub(r"\s*\([^)]*\)\s*giveaway\s*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+free\s+(at\s+egs\s+|on\s+egs\s+)?on\s+epic\s*games?\s*store.*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+free\s+for\s+mobile\s+on\s+egs.*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+free\s+on\s+mobile\b.*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+in\s+game\s+(items?|currency\s+pack).*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s*-\s*free\s+(on|via|at|for|to)\b.*$", "", t, flags=re.IGNORECASE)
    t = re.sub(
        r"\s+free\s+on\s+(steam|egs|itchio|itch\.io|gog|indiegala).*$",
        "",
        t,
        flags=re.IGNORECASE,
    )
    # ITAD repeats the store ("X on Steam on Steam"), so strip until stable.
    n = 1
    while n:
        t, n = re.subn(
            r"\s+on\s+(steam|egs|gog|itch\.?io|indiegala(\s+store)?|epic\s*games?\s*store)\s*$",
            "",
            t,
            flags=re.IGNORECASE,
        )
    t = re.sub(r"\s+-\s+chapters?[\s\d,]+.*$", "", t, flags=re.IGNORECASE)
    # GamerPower "… Steam Key Giveaway" / "(Steam) Key" (before bare giveaway).
    t = re.sub(r"\s+steam\s+key(?:\s+giveaway)?\s*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s*\(steam\)\s+key(?:\s+giveaway)?\s*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+giveaway\s*$", "", t, flags=re.IGNORECASE)
    return t.strip()


def normalize_title(name: str) -> str:
    s = (name or "").lower()
    s = re.sub(r"[\u2122\u00ae\u00a9]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(
        r"\b(remastered|edition|complete|gold|definitive|enhanced|classic|goty|"
        r"of the year|game of the year|special|standard|deluxe|collection|"
        r"anthology|pack|the|hd|remake)\b",
        " ",
        s,
    )
    return re.sub(r"\s+", " ", s).strip()


def _number_tokens(s: str) -> set[str]:
    return set(_NUMBER_TOKENS.findall(s))


def close_enough_title(target: str, candidate: str) -> bool:
    """Substring fallback for Steam store search — reject sequels and spin-offs."""
    if not candidate:
        return False
    if candidate == target:
        return True
    if candidate not in target and target not in candidate:
        return False
    if _number_tokens(candidate) - _number_tokens(target):
        return False
    if not candidate.startswith(target):
        return False
    suffix = candidate[len(target) :].strip()
    if not suffix:
        return True
    if _SPINOFF_MARKERS.search(suffix):
        return False
    return len(suffix.split()) <= 2


# Non-Steam wishlist catalogs that Steam review/tag enrichers also cover.
# games_wishlist.json (Steam) gets reviews from fetch_wishlist directly.
WISHLIST_STORE_FILES: tuple[tuple[str, str, None], ...] = tuple(
    (f"games_wishlist_{s}.json", f"wishlist_{s}", None)
    for s in ("epic", "gog", "humble", "nintendo", "psn", "ubisoft", "xbox")
)


def _wishlist_fetcher_key(store: str) -> str:
    """``wishlist_gog`` -> ``wishlistGog`` (key into WISHLIST_ID_RULES)."""
    return "wishlist" + store.removeprefix("wishlist_").capitalize()


def steam_map_key(store: str, row: dict) -> str:
    """Key into steam_review_map.json and personal overrides.

    Wishlist rows use the dashboard's ``wishlist:<id>`` key, built by the same
    per-store rules as ITAD lookups (``shared/wishlist_keys.py``). GOG ids are
    stored raw but the dashboard prefixes them, so the rules matter there.
    """
    if store.startswith("wishlist_"):
        key = wishlist_lookup_key(_wishlist_fetcher_key(store), row)
        return key or f"wishlist:{row.get('id')}"
    return f"{store}:{row.get('id')}"


def legacy_wishlist_map_key(store: str, row: dict) -> str | None:
    """Pre-fix key (``wishlist:<raw id>``) when it differs from the current key."""
    if not store.startswith("wishlist_"):
        return None
    legacy = f"wishlist:{row.get('id')}"
    return legacy if legacy != steam_map_key(store, row) else None


def migrate_legacy_wishlist_keys(mapping: dict, store: str, rows: list[dict]) -> int:
    """Move ``wishlist:<raw id>`` map entries to the current key. Returns entries moved."""
    moved = 0
    for row in rows:
        legacy = legacy_wishlist_map_key(store, row)
        if legacy is None or legacy not in mapping:
            continue
        current = steam_map_key(store, row)
        value = mapping.pop(legacy)
        if current not in mapping:
            mapping[current] = value
        moved += 1
    return moved


# Store-listing decorations that make Steam storesearch return nothing for a
# title Steam does sell. Remastered / Director's Cut are left alone: Steam
# usually lists those as separate apps with their own reviews.
_SEARCH_SUFFIXES = (
    re.compile(r"\s+trophies$", re.IGNORECASE),
    re.compile(r"\s*[\(\[][^\)\]]*[\)\]]$"),
    re.compile(
        r"\s*[-:]?\s*(?:for\s+)?(?:nintendo\s+switch(?:\s+2)?|ps[45]|playstation\s*[45]"
        r"|xbox(?:\s+one|\s+series\s+x\|s|\s+series)?)(?:\s+(?:edition|version))?$",
        re.IGNORECASE,
    ),
    re.compile(r"\s*[-:]?\s*(?:goty|game\s+of\s+the\s+year)(?:\s+edition)?$", re.IGNORECASE),
    re.compile(r"\s*[-:]?\s*digital\s+deluxe(?:\s+edition)?$", re.IGNORECASE),
    # One word only: "Chaosbane Slayer Edition" must keep "Chaosbane".
    re.compile(r"\s*[-:]?\s*(?:[\w'\u2019]+\s+)?edition$", re.IGNORECASE),
)


def search_title_variants(name: str) -> list[str]:
    """Cleaner Steam search terms to try when the raw store title finds nothing.

    Returns [] when cleaning would not change the title, so callers only spend
    an extra store search on titles that carry edition/platform decorations.
    """
    raw = re.sub(r"\s+", " ", str(name or "")).strip()
    s = re.sub(r"[\u2122\u00ae\u00a9]", "", raw).strip()
    changed = True
    while changed and s:
        changed = False
        for pat in _SEARCH_SUFFIXES:
            nxt = pat.sub("", s).strip(" -:")
            if nxt != s and nxt:
                s = nxt
                changed = True
    if not s or s.casefold() == raw.casefold():
        return []
    return [s]


def pick_appid(items: list[dict], name: str) -> int | None:
    """Pick the most likely Steam appid from storesearch items (no network)."""
    if not items:
        return None
    target = normalize_title(name)
    for item in items:
        if normalize_title(str(item.get("name") or "")) == target:
            try:
                return int(item["id"])
            except (KeyError, TypeError, ValueError):
                continue
    first = items[0]
    first_norm = normalize_title(str(first.get("name") or ""))
    if first_norm and close_enough_title(target, first_norm):
        try:
            return int(first["id"])
        except (KeyError, TypeError, ValueError):
            return None
    return None


def appid_from_steam_url(url: str) -> int | None:
    """Extract Steam appid from a store.steampowered.com/app/<id> URL."""
    m = _STEAM_APP_URL.search(str(url or ""))
    if not m:
        return None
    try:
        return int(m.group("appid"))
    except (TypeError, ValueError):
        return None
