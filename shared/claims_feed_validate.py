"""Validate a free-claims feed before building, publishing, or merging it."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.claims_history import (  # noqa: E402
    FALLBACK_FEED,
    KNOWN_TITLE_CORRECTIONS,
    WEB_FEED,
    correct_claim_title,
    git_env,
    parse_time,
    read_feed,
    rows_by_id,
    seconds,
)
from shared.claims_paths import resolve_approved_path  # noqa: E402
from shared.free_claims_sources import (  # noqa: E402
    is_epic_mobile_store,
    item_missing_link_fields,
    normalize_claim_urls,
)


class ClaimsValidationError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        shown = errors[:20]
        more = f"; and {len(errors) - len(shown)} more" if len(errors) > len(shown) else ""
        super().__init__("free-claims feed validation failed: " + "; ".join(shown) + more)


def load_approved(path: Path | None) -> dict:
    if path is None or not Path(path).exists():
        return {}
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ClaimsValidationError([f"cannot read owner decisions {Path(path).name}: {exc}"]) from exc
    if not isinstance(doc, dict):
        raise ClaimsValidationError([f"owner decisions {Path(path).name} must be an object"])
    return doc


def _override(approved: dict | None, key: str) -> dict:
    overrides = (approved or {}).get("field_overrides") or {}
    value = overrides.get(key) if isinstance(overrides, dict) else None
    return value if isinstance(value, dict) else {}


def _same_date(a: object, b: object) -> bool:
    left, right = seconds(a), seconds(b)
    if left is not None and right is not None:
        return left == right
    return a == b


def validate_feed(
    doc: object,
    *,
    fallback: object = None,
    check_fallback: bool = False,
    before: dict | None = None,
    approved: dict | None = None,
    manual_ids: set[str] | None = None,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        return ["feed must be an object with an items list"]
    if check_fallback:
        if not isinstance(fallback, dict) or not isinstance(fallback.get("items"), list):
            errors.append(f"{FALLBACK_FEED.as_posix()} must be an object with an items list")
        elif doc != fallback:
            errors.append(
                f"{WEB_FEED.as_posix()} and {FALLBACK_FEED.as_posix()} differ; rebuild the feed"
            )
    if doc.get("generated_at") is not None and parse_time(doc.get("generated_at")) is None:
        errors.append("generated_at is not a valid date")

    previous = rows_by_id(before)
    seen: set[str] = set()
    stores = (approved or {}).get("store_overrides") or {}
    for index, item in enumerate(doc["items"]):
        if not isinstance(item, dict):
            errors.append(f"items[{index}] must be an object")
            continue
        key = str(item.get("id") or "").strip()
        label = key or f"items[{index}]"
        for field in ("id", "store", "title"):
            if not isinstance(item.get(field), str) or not item[field].strip():
                errors.append(f"{label}: missing or invalid {field}")
        if key:
            if key in seen:
                errors.append(f"{label}: duplicate id")
            seen.add(key)

        missing = item_missing_link_fields(item)
        if missing:
            errors.append(f"{label}: missing {', '.join(missing)}")
        links: list[object] = []
        if item.get("claim_url"):
            links.append(item.get("claim_url"))
        if isinstance(item.get("claim_urls"), dict):
            links.extend(v for v in item["claim_urls"].values() if v)
        elif item.get("claim_urls") is not None:
            errors.append(f"{label}: claim_urls must be an object")
        for link in links:
            if not isinstance(link, str) or not link.startswith(("http://", "https://")):
                errors.append(f"{label}: invalid claim link")
        if is_epic_mobile_store(item.get("store")) and item.get("claim_urls"):
            if not normalize_claim_urls(item["claim_urls"]):
                errors.append(f"{label}: invalid mobile claim links")

        for field in ("first_seen", "ends_at"):
            value = item.get(field)
            if value not in (None, "") and parse_time(value) is None:
                errors.append(f"{label}: {field} is not a valid date")

        title = item.get("title")
        for wrong, right in KNOWN_TITLE_CORRECTIONS.items():
            if isinstance(title, str) and wrong in title:
                errors.append(f"{label}: misspelled {wrong}; expected {right}")

        prior = previous.get(key)
        if prior and prior.get("first_seen"):
            old = seconds(prior.get("first_seen"))
            new = seconds(item.get("first_seen"))
            if old is not None:
                if new is None:
                    errors.append(f"{label}: first_seen was removed (was {prior['first_seen']})")
                elif new > old:
                    errors.append(
                        f"{label}: first_seen moved later from {prior['first_seen']} "
                        f"to {item.get('first_seen')}"
                    )

        # Manual entries are authored directly and do not receive auto-feed overrides.
        if manual_ids is not None:
            if key in manual_ids:
                continue
        elif item.get("source") == "manual":
            continue
        for field, expected in _override(approved, key).items():
            if field not in ("title", "claim_url", "claim_urls", "ends_at") or not expected:
                continue
            actual = item.get(field)
            if field == "ends_at":
                matches = _same_date(actual, expected)
            elif field == "claim_urls":
                matches = normalize_claim_urls(actual or {}) == normalize_claim_urls(expected)
            elif field == "title":
                matches = actual == correct_claim_title(str(expected).strip())
            else:
                matches = actual == str(expected).strip()
            if not matches:
                errors.append(f"{label}: {field} does not match the owner override")
        if isinstance(stores, dict) and stores.get(key):
            if str(item.get("store") or "").lower() != str(stores[key]).strip().lower():
                errors.append(f"{label}: store does not match the owner override")
    return errors


def unexplained_title_changes(
    before: dict | None, after: dict, approved: dict | None = None
) -> list[str]:
    previous = rows_by_id(before)
    changed: list[str] = []
    for key, item in rows_by_id(after).items():
        prior = previous.get(key)
        if not prior or prior.get("title") == item.get("title"):
            continue
        title = item.get("title")
        override = _override(approved, key).get("title")
        if override and title == correct_claim_title(str(override).strip()):
            continue
        if title == correct_claim_title(prior.get("title")):
            continue
        changed.append(key)
    return sorted(changed)


def load_manual_ids(root: Path, approved: dict | None) -> set[str] | None:
    """Manual input rows win over auto-feed overrides; None when no input exists."""
    if not approved or not (approved.get("field_overrides") or approved.get("store_overrides")):
        return None
    path = Path(root) / os.environ.get("BAKLOG_FREE_CLAIMS_INPUT", "free-claims.input.json")
    if not path.is_file():
        return None
    try:
        doc = read_feed(path)
    except (OSError, ValueError) as exc:
        raise ClaimsValidationError([f"cannot read manual claims {path.name}: {exc}"]) from exc
    require = os.environ.get("BAKLOG_REQUIRE_MANUAL_APPROVAL") == "1"
    ids: set[str] = set()
    for row in doc["items"]:
        if not isinstance(row, dict):
            continue
        if require:
            if row.get("approved") is not True:
                continue
        elif row.get("approved") is False:
            continue
        key = str(row.get("id") or "").strip()
        if key:
            ids.add(key)
    return ids


def validate_files(
    web: Path,
    fallback: Path,
    *,
    before: dict | None = None,
    approved: dict | None = None,
    manual_ids: set[str] | None = None,
) -> dict:
    docs = []
    errors = []
    for path in (Path(web), Path(fallback)):
        try:
            docs.append(read_feed(path))
        except (OSError, ValueError) as exc:
            errors.append(f"cannot read {path.as_posix()}: {exc}")
            docs.append(None)
    if errors:
        raise ClaimsValidationError(errors)
    errors = validate_feed(
        docs[0],
        fallback=docs[1],
        check_fallback=True,
        before=before,
        approved=approved,
        manual_ids=manual_ids,
    )
    if errors:
        raise ClaimsValidationError(errors)
    return docs[0]


def read_git_feed(root: Path, ref: str) -> dict:
    proc = subprocess.run(
        ["git", "-C", str(root), "show", f"{ref}:{WEB_FEED.as_posix()}"],
        capture_output=True,
        check=False,
        timeout=60,
        env=git_env(),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        raise ClaimsValidationError([f"cannot read baseline {ref}:{WEB_FEED.as_posix()}"])
    try:
        doc = json.loads(proc.stdout.decode("utf-8-sig"))
    except ValueError as exc:
        raise ClaimsValidationError([f"baseline {ref} is not valid JSON"]) from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        raise ClaimsValidationError([f"baseline {ref} is not a valid feed"])
    return doc


def validate_scrape(scrape: dict, before: dict) -> list[str]:
    """Reject a scrape that resets history already stored in the shared scrape."""
    errors: list[str] = []
    previous = rows_by_id(before)
    for key, item in rows_by_id(scrape).items():
        prior = previous.get(key)
        if not prior:
            continue
        old, new = seconds(prior.get("first_seen")), seconds(item.get("first_seen"))
        if old is not None and (new is None or new > old):
            errors.append(
                f"{key}: scraped first_seen moved later or was removed "
                f"(was {prior['first_seen']}, now {item.get('first_seen')})"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--web", type=Path)
    parser.add_argument("--fallback", type=Path)
    baseline = parser.add_mutually_exclusive_group()
    baseline.add_argument("--before", type=Path)
    baseline.add_argument("--base-ref")
    parser.add_argument("--approved", type=Path)
    parser.add_argument("--scrape", type=Path, help="Also check this scrape against --before-scrape")
    parser.add_argument("--before-scrape", type=Path)
    parser.add_argument("--json-out", type=Path, help="Write unexplained title changes")
    args = parser.parse_args(argv)
    root = args.root
    try:
        before = None
        if args.before:
            before = read_feed(args.before)
        elif args.base_ref:
            before = read_git_feed(root, args.base_ref)
        approved = load_approved(args.approved or resolve_approved_path(root))
        doc = validate_files(
            args.web or root / WEB_FEED,
            args.fallback or root / FALLBACK_FEED,
            before=before,
            approved=approved,
            manual_ids=load_manual_ids(root, approved),
        )
        if args.scrape and args.before_scrape and args.before_scrape.is_file():
            errors = validate_scrape(read_feed(args.scrape), read_feed(args.before_scrape))
            if errors:
                raise ClaimsValidationError(errors)
    except (ClaimsValidationError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    titles = unexplained_title_changes(before, doc, approved)
    if args.json_out:
        args.json_out.write_text(json.dumps({"title_changes": titles}), encoding="utf-8")
    if titles:
        print("Title changes requiring review: " + ", ".join(titles))
    print(f"Free-claims feed valid: {len(doc['items'])} item(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
