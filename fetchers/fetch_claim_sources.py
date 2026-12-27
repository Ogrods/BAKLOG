#!/usr/bin/env python3
"""Fetch auto-discovered free claimable games from Epic, GamerPower, and ITAD RSS."""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import requests

from fetchers._base import configure_stdout, refuse_empty_result
from fetchers._progress import RunStats, started
from shared.claims_history import (
    ClaimsHistoryError,
    earliest_first_seen,
    load_history,
    rows_by_id,
)
from shared.free_claims_sources import (
    EPIC_FREE_GAMES_URL,
    GAMERPOWER_ATTRIBUTION,
    GAMERPOWER_URL,
    ITAD_GIVEAWAYS_RSS,
    carry_claim_enrichment,
    dedup_claim_items_by_id,
    norm_title,
    parse_epic_payload,
    parse_gamerpower_payload,
    parse_itad_rss,
)
from shared.safe_write import safe_write_text

OUTPUT_PATH = Path("curated/free_claims.auto.json")
USER_AGENT = "BAKLOG-fetch_claim_sources/1.0"
REQUEST_TIMEOUT = 30
DEBUG_CLAIMS = os.environ.get("BAKLOG_DEBUG_CLAIMS") == "1"
_RETRYABLE_HTTP = frozenset({429, 500, 502, 503, 504})
_RETRY_BACKOFF = (2, 5, 10)


def _debug_claims(msg: str) -> None:
    if DEBUG_CLAIMS:
        print(f"  [claims-debug] {msg}", flush=True)


def _request_get(url: str, *, headers: dict[str, str], timeout: int = REQUEST_TIMEOUT) -> requests.Response:
    """GET with retries on 429/5xx and transient network errors."""
    import time

    last_exc: BaseException | None = None
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            if resp.status_code in _RETRYABLE_HTTP:
                last_exc = requests.HTTPError(
                    f"{resp.status_code} from {url}", response=resp
                )
                if attempt < 2:
                    time.sleep(_RETRY_BACKOFF[min(attempt, len(_RETRY_BACKOFF) - 1)])
                    continue
            resp.raise_for_status()
            return resp
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(_RETRY_BACKOFF[min(attempt, len(_RETRY_BACKOFF) - 1)])
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("retry loop exited without response")


def _fetch_json(url: str) -> dict | list:
    resp = _request_get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    data = resp.json()
    if not isinstance(data, (dict, list)):
        raise ValueError(f"unexpected JSON type from {url}")
    return data


def _fetch_text(url: str) -> str:
    resp = _request_get(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/xml, text/xml",
        },
    )
    return resp.text


def fetch_epic_claims(*, now: datetime | None = None) -> list[dict]:
    payload = _fetch_json(EPIC_FREE_GAMES_URL)
    if not isinstance(payload, dict):
        raise ValueError("Epic feed must be a JSON object")
    return parse_epic_payload(payload, now=now)


def fetch_gamerpower_claims() -> list[dict]:
    payload = _fetch_json(GAMERPOWER_URL)
    if not isinstance(payload, list):
        raise ValueError("GamerPower feed must be a JSON array")
    return parse_gamerpower_payload(payload)


def fetch_itad_claims() -> list[dict]:
    xml_text = _fetch_text(ITAD_GIVEAWAYS_RSS)
    return parse_itad_rss(xml_text)


def collect_claims(
    sources: set[str],
    *,
    now: datetime | None = None,
    stats: RunStats | None = None,
) -> tuple[list[dict], dict[str, int]]:
    counts: dict[str, int] = {}
    collected: list[dict] = []

    if "epic" in sources:
        try:
            items = fetch_epic_claims(now=now)
            counts["epic"] = len(items)
            collected.extend(items)
        except (requests.RequestException, ValueError) as exc:
            if stats:
                stats.warn(f"Epic source skipped: {exc}")

    if "gamerpower" in sources:
        try:
            items = fetch_gamerpower_claims()
            counts["gamerpower"] = len(items)
            collected.extend(items)
        except (requests.RequestException, ValueError) as exc:
            if stats:
                stats.warn(f"GamerPower source skipped: {exc}")

    if "itad" in sources:
        try:
            items = fetch_itad_claims()
            counts["itad"] = len(items)
            collected.extend(items)
        except (requests.RequestException, ValueError) as exc:
            if stats:
                stats.warn(f"ITAD source skipped: {exc}")

    deduped = dedup_claim_items_by_id(collected)
    if DEBUG_CLAIMS:
        _debug_claims(f"per-source counts: {counts or {}}")
        _debug_claims(f"collected before id-dedup: {len(collected)}")
        _debug_claims(f"after dedup_claim_items_by_id: {len(deduped)}")
        title_keys: dict[str, list[str]] = {}
        for item in deduped:
            title = norm_title(item.get("title"))
            if not title:
                continue
            title_keys.setdefault(title, []).append(str(item.get("id") or ""))
        dup_titles = {k: v for k, v in title_keys.items() if len(v) > 1}
        if dup_titles:
            _debug_claims(
                f"title collisions (kept for admin DUPE stamp): "
                f"{len(dup_titles)} title(s), e.g. {list(dup_titles.items())[:3]}"
            )
    return deduped, counts


def _load_prior_source_counts(output: Path) -> dict[str, int]:
    if not output.is_file():
        return {}
    try:
        doc = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    raw = doc.get("sources") or {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): int(v) for k, v in raw.items() if str(k).strip()}


def _load_existing_items(output: Path) -> tuple[dict[str, dict], int]:
    """Return ({id: row}, total_row_count) from a prior auto feed, if present."""
    existing_by_id: dict[str, dict] = {}
    count = 0
    if output.is_file():
        try:
            old_doc = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return existing_by_id, 0
        for row in old_doc.get("items") or []:
            if not isinstance(row, dict):
                continue
            count += 1
            row_id = str(row.get("id") or "").strip()
            if row_id:
                existing_by_id[row_id] = row
    return existing_by_id, count


def _stamp_first_seen(
    items: list[dict],
    existing_by_id: dict[str, dict],
    fetched_at: str,
) -> None:
    """Set per-item first_seen: preserve the oldest stamp, else stamp this fetch."""
    for item in items:
        item_id = str(item.get("id") or "").strip()
        prior = item.get("first_seen")
        if not prior and item_id:
            prior = (existing_by_id.get(item_id) or {}).get("first_seen")
        item["first_seen"] = prior or fetched_at


def _stamp_last_seen(items: list[dict], fetched_at: str) -> None:
    """Mark rows a source actually returned this run (not carried-forward rows)."""
    for item in items:
        item["last_seen"] = fetched_at


def main() -> int:
    configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    parser.add_argument(
        "--source",
        choices=("all", "epic", "gamerpower", "itad"),
        default="all",
        help="Which source(s) to fetch (default: all)",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="Allow writing an empty feed (e.g. genuinely no live giveaways).",
    )
    parser.add_argument(
        "--allow-drift",
        action="store_true",
        help="Allow a feed sharply smaller than the prior run (partial source outage).",
    )
    args = parser.parse_args()

    stats = RunStats()
    t0 = started("fetch_claim_sources.py")

    if args.source == "all":
        sources = {"epic", "gamerpower", "itad"}
    else:
        sources = {args.source}

    items, counts = collect_claims(sources, stats=stats)
    fetched_at = datetime.now(UTC).isoformat()

    is_default_output = args.output.resolve() == OUTPUT_PATH.resolve()
    carry_by_id: dict[str, dict] | None = None
    history_doc: dict | None = None
    if is_default_output:
        root = Path.cwd()
        try:
            existing_by_id, scrapes, warnings = load_history(root, args.output)
        except ClaimsHistoryError as exc:
            stats.error(str(exc))
            return stats.finish("fetch_claim_sources", t0, exit_code=1)
        for warning in warnings:
            stats.warn(warning)
        if scrapes:
            history_doc = scrapes[0]
            carry_by_id = {
                key: existing_by_id.get(key, row)
                for key, row in rows_by_id(history_doc).items()
            }
            prior_count = sum(1 for row in history_doc["items"] if isinstance(row, dict))
        else:
            # Published feeds provide metadata, but do not resurrect removed scrape rows.
            carry_by_id = {}
            prior_count = 0
    else:
        existing_by_id, prior_count = _load_existing_items(args.output)
    if existing_by_id:
        items = [
            carry_claim_enrichment(item, existing_by_id.get(str(item.get("id") or "").strip()))
            for item in items
        ]
    _stamp_last_seen(items, fetched_at)
    carry_source = existing_by_id if carry_by_id is None else carry_by_id
    if carry_source:
        # A source that raised (network/parse hiccup) is absent from `counts`,
        # unlike a source that genuinely returned 0 (key present, value 0). When
        # at least one other source succeeded, carry that failed source's prior
        # rows forward so a transient single-source outage doesn't silently wipe
        # its claims from the feed (and the admin editor). Mirrors the published
        # feed carry-forward in build_free_claims.py.
        failed_sources = {s for s in sources if s not in counts}
        if failed_sources and counts:
            present_ids = {str(it.get("id") or "").strip() for it in items}
            carried = [
                row
                for row in carry_source.values()
                if str(row.get("source") or "") in failed_sources
                and str(row.get("id") or "").strip() not in present_ids
            ]
            if carried:
                stats.warn(
                    f"carried forward {len(carried)} item(s) from failed source(s): "
                    f"{', '.join(sorted(failed_sources))}"
                )
                items.extend(carried)

    _stamp_first_seen(items, existing_by_id, fetched_at)
    if is_default_output:
        for item in items:
            prior = existing_by_id.get(str(item.get("id") or "").strip())
            if prior:
                first = earliest_first_seen(prior.get("first_seen"), item.get("first_seen"))
                if first:
                    item["first_seen"] = first

    # Refuse to clobber a good feed with nothing (e.g. every source failed) —
    # mirrors the library fetcher exit-2 contract.
    code = refuse_empty_result(
        items,
        label="fetch_claim_sources",
        allow_empty=args.allow_empty,
        output_path=args.output,
    )
    if code is not None:
        return stats.finish("fetch_claim_sources", t0, exit_code=code)

    if is_default_output:
        raw_sources = (history_doc or {}).get("sources") or {}
        prior_sources = (
            {str(k) for k in raw_sources if str(k).strip()}
            if isinstance(raw_sources, dict)
            else set()
        )
    else:
        prior_sources = set(_load_prior_source_counts(args.output).keys())
    vanished_sources = prior_sources - set(counts.keys())
    if vanished_sources:
        present_sources = {str(it.get("source") or "").strip() for it in items if isinstance(it, dict)}
        unrecovered = vanished_sources - present_sources
        for src in sorted(vanished_sources):
            stats.warn(f"source {src} absent from fetch counts (was in prior feed)")
        if unrecovered and not args.allow_drift:
            stats.error(
                f"source(s) disappeared from fetch with no recovered rows: "
                f"{', '.join(sorted(unrecovered))}. "
                "Re-run with --allow-drift if this drop is real."
            )
            return stats.finish("fetch_claim_sources", t0, exit_code=3)

    # Refuse a suspicious shrink vs the prior feed (partial source outage) so a
    # half-collected run can't silently halve the published claims (exit 3).
    if not args.allow_drift and prior_count > 0:
        floor = max(1, prior_count // 2)
        if len(items) < floor:
            stats.error(
                f"fetch_claim_sources collected {len(items)} item(s) but the prior feed "
                f"had {prior_count} (under the 50% floor) — likely a partial source outage. "
                "Re-run with --allow-drift if this drop is real."
            )
            return stats.finish("fetch_claim_sources", t0, exit_code=3)

    has_gamerpower = any(item.get("source") == "gamerpower" for item in items)
    payload = {
        "fetched_at": fetched_at,
        "sources": counts,
        "attribution": [GAMERPOWER_ATTRIBUTION] if has_gamerpower else [],
        "items": items,
    }
    text = json.dumps(payload, indent=2, ensure_ascii=False)

    if args.dry_run:
        print(
            f"dry-run: would write {len(items)} claim(s) to {args.output} "
            f"(sources: {counts or 'none'})",
            flush=True,
        )
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        safe_write_text(args.output, text)
        print(
            f"Wrote {len(items)} claim(s) to {args.output} (sources: {counts or 'none'}).",
            flush=True,
        )

    stats.ok = len(items)
    return stats.finish("fetch_claim_sources", t0, exit_code=0, extra=f"{len(items)} claim(s)")


if __name__ == "__main__":
    raise SystemExit(main())
