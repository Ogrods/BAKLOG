"""Preserve free-claims history across local, private, and published feeds."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from shared.claims_paths import SCRAPE_NAME, internal_claims_dir, resolve_scrape_path
from shared.free_claims_sources import carry_claim_enrichment

WEB_FEED = Path("web/free-claims.json")
FALLBACK_FEED = Path("curated/free_claims.fallback.json")

KNOWN_TITLE_CORRECTIONS = {"Ishizucki": "Ishizuchi"}


class ClaimsHistoryError(RuntimeError):
    pass


def correct_claim_title(title: object) -> object:
    if not isinstance(title, str):
        return title
    for wrong, right in KNOWN_TITLE_CORRECTIONS.items():
        title = title.replace(wrong, right)
    return title


def parse_time(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def seconds(value: object) -> datetime | None:
    """Published feeds drop fractional seconds; compare at that precision."""
    parsed = parse_time(value)
    return parsed.replace(microsecond=0) if parsed is not None else None


def earliest_first_seen(*values: object) -> object:
    best = None
    best_time = None
    for value in values:
        current = seconds(value)
        if current is None:
            continue
        if best_time is None or current < best_time:
            best, best_time = value, current
    if best is not None:
        return best
    return next((v for v in values if v), None)


def read_feed(path: Path) -> dict:
    doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        raise ValueError("feed must be an object with an items list")
    return doc


def rows_by_id(doc: dict | None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not isinstance(doc, dict):
        return out
    items = doc.get("items")
    if not isinstance(items, list):
        return out
    for row in items:
        if isinstance(row, dict):
            key = str(row.get("id") or "").strip()
            if key and key not in out:
                out[key] = row
    return out


def git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}


def load_origin_main_feed(root: Path) -> dict | None:
    """Read the last fetched public main feed without contacting the network."""
    root = Path(root)
    if getattr(sys, "frozen", False) or not (root / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "show", f"origin/main:{WEB_FEED.as_posix()}"],
            capture_output=True,
            timeout=15,
            check=False,
            env=git_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0:
            return None
        doc = json.loads(proc.stdout.decode("utf-8-sig"))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if isinstance(doc, dict) and isinstance(doc.get("items"), list):
        return doc
    return None


def merge_history(docs: list[dict]) -> dict[str, dict]:
    """Merge rows by id; earlier documents win except for older first_seen stamps."""
    out: dict[str, dict] = {}
    for doc in docs:
        for key, row in rows_by_id(doc).items():
            if key not in out:
                out[key] = dict(row)
                continue
            merged = carry_claim_enrichment(out[key], row)
            first = earliest_first_seen(out[key].get("first_seen"), row.get("first_seen"))
            if first:
                merged["first_seen"] = first
            out[key] = merged
    return out


def scrape_paths(root: Path, local: Path) -> list[Path]:
    """Existing scrape files, newest valid one first."""
    local = Path(local)
    selected = resolve_scrape_path(root, local)
    paths = [selected, local]
    claims = internal_claims_dir(root)
    if claims is not None:
        paths.append(claims / SCRAPE_NAME)
    out: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            out.append(path)
    return out


def load_history(
    root: Path,
    local: Path,
    *,
    published: list[Path] | None = None,
    include_git: bool = True,
    strict: bool = True,
) -> tuple[dict[str, dict], list[dict], list[str]]:
    """Return combined history, valid scrape documents (newest first), and warnings."""
    warnings: list[str] = []
    scrapes: list[dict] = []
    pubs: list[dict] = []
    existing = 0

    def load(path: Path, target: list[dict]) -> None:
        nonlocal existing
        if not path.exists():
            return
        existing += 1
        try:
            target.append(read_feed(path))
        except (OSError, ValueError) as exc:
            warnings.append(f"could not read claims history {path}: {exc}")

    for path in scrape_paths(root, local):
        load(path, scrapes)
    for path in published if published is not None else [root / WEB_FEED, root / FALLBACK_FEED]:
        load(Path(path), pubs)
    if include_git:
        remote = load_origin_main_feed(root)
        if remote is not None:
            pubs.append(remote)

    if strict and existing and not scrapes and not pubs:
        raise ClaimsHistoryError(
            "all existing claims history files are unreadable; refusing to overwrite them. "
            + "; ".join(warnings)
        )

    epoch = datetime.min.replace(tzinfo=UTC)
    pubs.sort(key=lambda d: parse_time(d.get("generated_at")) or epoch, reverse=True)
    return merge_history(scrapes + pubs), scrapes, warnings


def reconcile_first_seen(
    items: list[dict],
    history: dict[str, dict],
    *,
    fill_missing: bool = True,
) -> list[dict]:
    """Copy items, restoring the earliest known first_seen for each id."""
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            out.append(item)
            continue
        row = dict(item)
        prior = history.get(str(row.get("id") or "").strip())
        if prior and (fill_missing or row.get("first_seen")):
            first = earliest_first_seen(row.get("first_seen"), prior.get("first_seen"))
            if first:
                row["first_seen"] = first
        out.append(row)
    return out


def newest_published_rows(
    paths: list[Path],
    remote: dict | None = None,
) -> dict[str, dict]:
    """Prior published rows from the newest snapshot first; original order breaks ties."""
    docs: list[dict] = []
    for path in paths:
        try:
            docs.append(read_feed(path))
        except (OSError, ValueError):
            continue
    if remote is not None:
        docs.append(remote)
    epoch = datetime.min.replace(tzinfo=UTC)
    docs.sort(key=lambda d: parse_time(d.get("generated_at")) or epoch, reverse=True)
    out: dict[str, dict] = {}
    for doc in docs:
        for key, row in rows_by_id(doc).items():
            if key not in out:
                out[key] = dict(row)
            else:
                out[key] = carry_claim_enrichment(out[key], row)
                first = earliest_first_seen(out[key].get("first_seen"), row.get("first_seen"))
                if first:
                    out[key]["first_seen"] = first
    return out
