"""Row-level freshness for Steam review scores.

Catalog rows carry ``steam_reviews_fetched_at`` (ISO UTC) next to
``steam_review_percent``. Rows without the stamp predate this field and count
as stalest, so each run refreshes a bounded batch oldest-first instead of
re-fetching the whole library at once.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from clients.steam_client import REVIEW_CACHE_TTL_SEC

FETCHED_AT_FIELD = "steam_reviews_fetched_at"
# ~0.75s throttle per review call: a batch adds about two minutes to a run.
REFRESH_BATCH = 150


def _parse(iso: Any) -> datetime | None:
    if not iso:
        return None
    try:
        ts = datetime.fromisoformat(str(iso))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def is_stale(row: dict, *, now: datetime | None = None, ttl_sec: float = REVIEW_CACHE_TTL_SEC) -> bool:
    ts = _parse(row.get(FETCHED_AT_FIELD))
    if ts is None:
        return True
    return (now or datetime.now(UTC)) - ts > timedelta(seconds=ttl_sec)


def stalest_rows(
    rows: Iterable[dict],
    appid_fn: Callable[[dict], int | None],
    *,
    limit: int = REFRESH_BATCH,
    now: datetime | None = None,
) -> list[dict]:
    """Scored rows with a Steam appid whose review stamp is missing or expired, oldest first."""
    epoch = datetime.min.replace(tzinfo=UTC)
    stale = [
        r
        for r in rows
        if r.get("steam_review_percent") is not None and appid_fn(r) and is_stale(r, now=now)
    ]
    stale.sort(key=lambda r: _parse(r.get(FETCHED_AT_FIELD)) or epoch)
    return stale[: max(0, limit)]


def apply_review_summary(row: dict, reviews: dict | None) -> bool:
    """Write review fields onto ``row``. A summary without a percent only refreshes the stamp."""
    if not reviews:
        return False
    fetched_at = reviews.get("fetched_at") or datetime.now(UTC).isoformat()
    if reviews.get("percent_positive") is None:
        row[FETCHED_AT_FIELD] = fetched_at
        return False
    row["steam_review_percent"] = reviews["percent_positive"]
    row["steam_review_count"] = reviews.get("total_reviews")
    row["steam_review_desc"] = reviews.get("review_score_desc")
    row[FETCHED_AT_FIELD] = fetched_at
    return True
