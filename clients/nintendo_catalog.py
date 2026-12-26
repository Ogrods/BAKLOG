"""Nintendo eShop catalog metadata for Nintendo library + wishlist rows.

Resolution path (US store):

  VGC ``application_id`` (title id, ``0100...``)
    -> ``ec.nintendo.com/apps/<titleId>/US`` 30x ``Location`` carries the NSUID
  NSUID (``7001...``)
    -> nintendo.com Algolia ``store_game_en_us`` record (``objectID`` == sku)

The Algolia key is the public search-only key nintendo.com ships to browsers;
Nintendo can rotate it, in which case :class:`NintendoCatalogKeyError` is raised.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
EC_APPS_URL = "https://ec.nintendo.com/apps/{title_id}/US"
POS_REDIRECT_URL = "https://www.nintendo.com/pos-redirect/{nsuid}?c=US&l=en"
PRODUCT_URL = "https://www.nintendo.com/us/store/products/{url_key}/"
SEARCH_URL = "https://www.nintendo.com/us/search/#q={query}"
HEADER_IMAGE_URL = (
    "https://assets.nintendo.com/image/upload/"
    "ar_16:9,c_lpad,w_656/b_white/f_auto/q_auto/{public_id}"
)

ALGOLIA_APP_ID = "U3B6GR4UA3"
ALGOLIA_SEARCH_KEY = "a29c6927638bfd8cee23993e51e721c9"
ALGOLIA_INDEX = "store_game_en_us"
ALGOLIA_HOST = f"https://{ALGOLIA_APP_ID.lower()}-dsn.algolia.net"
ALGOLIA_BATCH = 100

_NSUID_RE = re.compile(r"(7\d{13})")
_TITLE_ID_RE = re.compile(r"^[0-9a-fA-F]{16}$")

# Nintendo genre labels -> the Steam vocabulary the dashboard already filters on.
_GENRE_MAP = {
    "role playing": "RPG",
    "role-playing": "RPG",
    "rpg": "RPG",
    "simulator": "Simulation",
}
_GENRE_DROP = frozenset({"other", "games"})

# Row fields written by catalog_fields(); fetchers carry these across rebuilds.
CATALOG_FIELDS: tuple[str, ...] = (
    "nintendo_nsuid",
    "nintendo_url_key",
    "nintendo_genres",
    "nintendo_release_date",
    "nintendo_publisher",
    "nintendo_developer",
    "nintendo_esrb",
    "nintendo_player_count",
    "nintendo_play_modes",
    "nintendo_features",
    "nintendo_description",
    "nintendo_box_art",
    "nintendo_box_art_square",
    "nintendo_catalog_at",
)


class NintendoCatalogError(Exception):
    """Transient catalog failure (network / unexpected response)."""


class NintendoCatalogKeyError(NintendoCatalogError):
    """Algolia rejected the public search key (rotated or index restricted)."""


def is_title_id(value: Any) -> bool:
    return bool(_TITLE_ID_RE.match(str(value or "").strip()))


def sku_for_nsuid(nsuid: str) -> str:
    """Algolia ``objectID`` / store sku for an NSUID.

    The 4th digit is the product type (1 game, 5 DLC, 7 bundle) and carries
    into the sku: ``70010000084613`` -> ``7100084613``,
    ``70070000017904`` -> ``7700017904``.
    """
    digits = str(nsuid or "").strip()
    kind = digits[3] if len(digits) == 14 else "1"
    return f"7{kind}{digits[-8:]}"


def nsuid_from_location(location: str | None) -> str | None:
    match = _NSUID_RE.search(location or "")
    return match.group(1) if match else None


def resolve_nsuid(
    title_id: str,
    *,
    session: requests.Session | None = None,
    timeout: float = 15.0,
) -> str | None | bool:
    """Title id -> NSUID via the eShop redirect.

    Returns the NSUID, ``False`` when Nintendo has no US listing (404 / no
    NSUID in the redirect), or ``None`` on a transient failure (retry later).
    """
    http = session or requests
    try:
        resp = http.get(
            EC_APPS_URL.format(title_id=str(title_id).strip().lower()),
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException:
        return None
    if resp.status_code in (301, 302, 303, 307, 308):
        return nsuid_from_location(resp.headers.get("Location")) or False
    if resp.status_code == 404:
        return False
    return None


def _algolia_headers() -> dict[str, str]:
    return {
        "User-Agent": USER_AGENT,
        "X-Algolia-Application-Id": ALGOLIA_APP_ID,
        "X-Algolia-API-Key": ALGOLIA_SEARCH_KEY,
        "Content-Type": "application/json",
    }


def _algolia_post(
    path: str,
    body: dict[str, Any],
    *,
    session: requests.Session | None,
    timeout: float,
) -> dict[str, Any]:
    http = session or requests
    try:
        resp = http.post(
            f"{ALGOLIA_HOST}{path}",
            headers=_algolia_headers(),
            data=json.dumps(body),
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise NintendoCatalogError(f"Nintendo catalog request failed: {exc}") from exc
    if resp.status_code in (401, 403):
        raise NintendoCatalogKeyError(
            f"Nintendo catalog search key rejected (HTTP {resp.status_code}); "
            "nintendo.com may have rotated it."
        )
    if resp.status_code != 200:
        raise NintendoCatalogError(
            f"Nintendo catalog HTTP {resp.status_code}: {(resp.text or '')[:200]}"
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise NintendoCatalogError("Nintendo catalog response was not JSON") from exc
    return payload if isinstance(payload, dict) else {}


def fetch_records(
    skus: Iterable[str],
    *,
    session: requests.Session | None = None,
    timeout: float = 30.0,
    delay: float = 0.2,
) -> dict[str, dict[str, Any]]:
    """Batch-fetch catalog records by sku. Missing skus are simply absent."""
    wanted = list(dict.fromkeys(s for s in skus if s))
    out: dict[str, dict[str, Any]] = {}
    for start in range(0, len(wanted), ALGOLIA_BATCH):
        chunk = wanted[start : start + ALGOLIA_BATCH]
        payload = _algolia_post(
            "/1/indexes/*/objects",
            {"requests": [{"indexName": ALGOLIA_INDEX, "objectID": s} for s in chunk]},
            session=session,
            timeout=timeout,
        )
        for record in payload.get("results") or []:
            if isinstance(record, dict) and record.get("objectID"):
                out[str(record["objectID"])] = record
        if start + ALGOLIA_BATCH < len(wanted) and delay:
            time.sleep(delay)
    return out


def search_exact_title(
    name: str,
    *,
    session: requests.Session | None = None,
    timeout: float = 20.0,
) -> dict[str, Any] | None:
    """Title search that only accepts a hit whose normalized title equals ``name``."""
    from fetchers.nintendo_hybrid import norm_nintendo_title

    want = norm_nintendo_title(name)
    if not want:
        return None
    payload = _algolia_post(
        f"/1/indexes/{ALGOLIA_INDEX}/query",
        {"query": name, "hitsPerPage": 10},
        session=session,
        timeout=timeout,
    )
    for hit in payload.get("hits") or []:
        if not isinstance(hit, dict) or hit.get("topLevelCategoryCode") not in (None, "GAMES"):
            continue
        if norm_nintendo_title(str(hit.get("title") or "")) == want:
            return hit
    return None


def map_genres(labels: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(labels, list):
        return out
    for raw in labels:
        text = " ".join(str(raw or "").split()).strip()
        if not text or text.lower() in _GENRE_DROP:
            continue
        mapped = _GENRE_MAP.get(text.lower(), text)
        if mapped not in out:
            out.append(mapped)
    return out


def _iso_day(value: Any) -> str | None:
    text = str(value or "").strip()
    return text[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", text) else None


def _image_url(public_id: Any) -> str | None:
    text = str(public_id or "").strip()
    if not text:
        return None
    if text.startswith("http"):
        return text
    return HEADER_IMAGE_URL.format(public_id=text.lstrip("/"))


def _clean_str(value: Any) -> str | None:
    text = " ".join(str(value or "").split()).strip()
    return text or None


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [s for s in (_clean_str(v) for v in value) if s]


def catalog_fields(record: dict[str, Any], *, now_iso: str | None = None) -> dict[str, Any]:
    """Project an Algolia record into namespaced ``nintendo_*`` row fields."""
    rating = record.get("contentRating")
    esrb = rating.get("label") if isinstance(rating, dict) else None
    return {
        "nintendo_nsuid": _clean_str(record.get("nsuid")),
        "nintendo_url_key": _clean_str(record.get("urlKey")),
        "nintendo_genres": map_genres(record.get("gameGenreLabels")),
        "nintendo_release_date": _iso_day(record.get("releaseDate")),
        "nintendo_publisher": _clean_str(record.get("softwarePublisher")),
        "nintendo_developer": _clean_str(record.get("softwareDeveloper")),
        "nintendo_esrb": _clean_str(esrb),
        "nintendo_player_count": _clean_str(record.get("playerCount")),
        "nintendo_play_modes": _str_list(record.get("playModes")),
        "nintendo_features": _str_list(record.get("gameFeatureLabels")),
        "nintendo_description": _clean_str(record.get("description")),
        "nintendo_box_art": _image_url(record.get("productImage")),
        "nintendo_box_art_square": _clean_str(record.get("productImageSquare")),
        "nintendo_catalog_at": now_iso or datetime.now(UTC).isoformat(),
    }


def nintendo_link(
    *,
    url_key: str | None = None,
    nsuid: str | None = None,
    title_id: str | None = None,
    name: str | None = None,
) -> str:
    """Best working nintendo.com link for a row (product page > redirects > search)."""
    if url_key:
        return PRODUCT_URL.format(url_key=url_key.strip("/"))
    if nsuid and _NSUID_RE.fullmatch(str(nsuid).strip()):
        return POS_REDIRECT_URL.format(nsuid=str(nsuid).strip())
    if title_id and is_title_id(title_id):
        return EC_APPS_URL.format(title_id=str(title_id).strip().lower())
    return SEARCH_URL.format(query=quote((name or "").strip()))


def project_nintendo_catalog(row: dict[str, Any]) -> dict[str, Any]:
    """Apply cached ``nintendo_*`` catalog fields onto display fields (Nintendo wins).

    Idempotent: fetchers call this after rebuilding a row so a fresh sync does
    not revert genres, release date, art, or the store link.
    """
    if not row.get("nintendo_nsuid"):
        return row
    from clients.steam_metadata import drop_steam_fill_provenance

    supplied: list[str] = []
    genres = row.get("nintendo_genres")
    if isinstance(genres, list) and genres:
        row["genres"] = list(genres)
        supplied.append("genres")
    if row.get("nintendo_release_date"):
        row["release_date"] = row["nintendo_release_date"]
        supplied.append("release_date")
    if row.get("nintendo_publisher"):
        row["publishers"] = [row["nintendo_publisher"]]
        row.setdefault("publisher", row["nintendo_publisher"])
        supplied.append("publishers")
    if row.get("nintendo_developer"):
        row["developers"] = [row["nintendo_developer"]]
        supplied.append("developers")
    drop_steam_fill_provenance(row, supplied)
    steam_art = row.get("image_source") in ("steam_search", "steam_search_upgrade")
    if row.get("nintendo_box_art"):
        row["header_image"] = row["nintendo_box_art"]
        if steam_art:
            row["library_image"] = row.get("nintendo_box_art_square") or row["nintendo_box_art"]
        row["image_source"] = "nintendo"
    if not row.get("library_image"):
        row["library_image"] = row.get("nintendo_box_art_square") or row.get("nintendo_box_art")
    row["store_url"] = nintendo_link(
        url_key=row.get("nintendo_url_key"),
        nsuid=row.get("nintendo_nsuid"),
    )
    return row


def carry_catalog_fields(fresh: dict[str, Any], cached: dict[str, Any] | None) -> dict[str, Any]:
    """Copy ``nintendo_*`` catalog fields from a cached row onto a rebuilt one."""
    if cached:
        for key in CATALOG_FIELDS:
            if key in cached and key not in fresh:
                fresh[key] = cached[key]
    return project_nintendo_catalog(fresh)
