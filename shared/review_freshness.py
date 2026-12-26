"""Row-level freshness for Steam review scores.

Catalog rows carry ``steam_reviews_fetched_at`` (ISO UTC) next to
``steam_review_percent``. Rows without the stamp predate this field and count
as stalest, so each run refreshes a bounded batch oldest-first instead of
re-fetching the whole library at once.

``steam_reviews_checked_at`` records the last *attempt*. A row whose refetch
failed (or came back empty) keeps its old ``fetched_at`` but is not retried for
``REVIEW_RETRY_SEC``, so one bad row cannot occupy the batch run after run.

Sync pair: ``js/fetcher/source-meta.js`` ``REVIEW_STALE_MS`` / ``REVIEW_RETRY_MS`` /
``isReviewStale`` (``tests/sync-pairs.test.js``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from clients.steam_client import REVIEW_CACHE_TTL_SEC

FETCHED_AT_FIELD = "steam_reviews_fetched_at"
CHECKED_AT_FIELD = "steam_reviews_checked_at"
# ~0.75s throttle per review call: a batch adds about two minutes to a run.
REFRESH_BATCH = 150
# A failed or empty refetch is not retried sooner than this.
REVIEW_RETRY_SEC = 3 * 24 * 3600


def _parse(iso: Any) -> datetime | None:
    if not iso:
        return None
    try:
        ts = datetime.fromisoformat(str(iso))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def is_stale(row: dict, *, now: datetime | None = None, ttl_sec: float = REVIEW_CACHE_TTL_SEC) -> bool:
    now = now or datetime.now(UTC)
    checked = _parse(row.get(CHECKED_AT_FIELD))
    if checked is not None and now - checked < timedelta(seconds=REVIEW_RETRY_SEC):
        return False
    ts = _parse(row.get(FETCHED_AT_FIELD))
    if ts is None:
        return True
    return now - ts > timedelta(seconds=ttl_sec)


def _last_touch(row: dict) -> datetime:
    epoch = datetime.min.replace(tzinfo=UTC)
    return max(_parse(row.get(FETCHED_AT_FIELD)) or epoch, _parse(row.get(CHECKED_AT_FIELD)) or epoch)


def stalest_rows(
    rows: Iterable[dict],
    appid_fn: Callable[[dict], int | None],
    *,
    limit: int = REFRESH_BATCH,
    now: datetime | None = None,
    include_unscored: bool = False,
) -> list[dict]:
    """Rows with a Steam appid whose review stamp is missing or expired, oldest first.

    Scored rows only by default. Steam's own catalogs pass ``include_unscored`` so a
    game that had no score when first fetched (unreleased, new) gets another look.
    """
    stale = [
        r
        for r in rows
        if (include_unscored or r.get("steam_review_percent") is not None)
        and appid_fn(r)
        and is_stale(r, now=now)
    ]
    stale.sort(key=_last_touch)
    return stale[: max(0, limit)]


def mark_review_checked(row: dict, *, now: datetime | None = None) -> None:
    """Record a refresh attempt (success or not) so the row leaves the stale queue for a while."""
    row[CHECKED_AT_FIELD] = (now or datetime.now(UTC)).isoformat()


def apply_review_summary(row: dict, reviews: dict | None) -> bool:
    """Write review fields onto ``row``. A summary without a percent keeps any known score."""
    if not reviews:
        return False
    confirmed_at = reviews.get("fetched_at")
    mark_review_checked(row)
    if reviews.get("percent_positive") is None:
        # No percentage confirms the existing score. Keep its old stamp and
        # retry after the short retry window recorded by checked_at.
        if confirmed_at and row.get("steam_review_percent") is None:
            row[FETCHED_AT_FIELD] = confirmed_at
        return False
    fetched_at = confirmed_at or datetime.now(UTC).isoformat()
    row["steam_review_percent"] = reviews["percent_positive"]
    row["steam_review_count"] = reviews.get("total_reviews")
    row["steam_review_desc"] = reviews.get("review_score_desc")
    row[FETCHED_AT_FIELD] = fetched_at
    return True


def clear_review_fields(row: dict) -> None:
    """Forget every review field and the match that produced it."""
    for key in (
        "steam_review_percent",
        "steam_review_count",
        "steam_review_desc",
        FETCHED_AT_FIELD,
        CHECKED_AT_FIELD,
        "steam_appid",
    ):
        row[key] = None
