"""Admin-only /api/internal/* route handlers (keeps server.py lean)."""

from __future__ import annotations

import json
import subprocess
import sys
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler
from typing import Any

from shared.free_claims_sources import (
    is_epic_mobile_store,
    item_missing_link_fields,
    normalize_claim_urls,
)


def _is_safe_http_url(url: str) -> bool:
    u = str(url or "").strip()
    return u.startswith("http://") or u.startswith("https://")


def _srv():
    import server

    return server


def _approved_path(s, root):
    """Owner claim decisions: env, then sibling baklog-internal/claims, then curated/."""
    from shared.claims_paths import resolve_approved_path

    return resolve_approved_path(root, root / s.FREE_CLAIMS_APPROVED_PATH)


def _scrape_path(s, root):
    """Claims scrape for admin views: newer of local curated/ and the private CI scrape."""
    from shared.claims_paths import resolve_scrape_path

    return resolve_scrape_path(root, root / s.FREE_CLAIMS_AUTO_PATH)


def validate_free_claims_payload(doc: dict[str, Any]) -> str | None:
    s = _srv()
    items = doc.get("items")
    if not isinstance(items, list):
        return "items must be a list"
    too_large = s._admin_list_too_large(
        items, cap=s.MAX_ADMIN_CLAIM_ITEMS, label="items",
    )
    if too_large:
        return too_large
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            return f"items[{i}] must be an object"
        for field in ("id", "store", "title"):
            if not str(item.get(field) or "").strip():
                return f"items[{i}] missing {field}"
        missing_links = item_missing_link_fields(item)
        if missing_links:
            if "claim_urls" in missing_links:
                return (
                    f"items[{i}] epic_mobile requires at least one of "
                    f"claim_urls.ios / claim_urls.android"
                )
            return f"items[{i}] missing claim_url"
        if not is_epic_mobile_store(item.get("store")):
            claim_url = str(item.get("claim_url") or "")
            if not _is_safe_http_url(claim_url):
                return f"items[{i}] claim_url must start with http:// or https://"
        else:
            claim_urls = normalize_claim_urls(item.get("claim_urls"))
            for platform, url in claim_urls.items():
                if not _is_safe_http_url(url):
                    return (
                        f"items[{i}] claim_urls.{platform} must start with "
                        f"http:// or https://"
                    )
        premium_only = item.get("premium_only")
        if premium_only is not None and not isinstance(premium_only, bool):
            return f"items[{i}] premium_only must be a boolean"
    return None


def validate_approved_payload(doc: dict[str, Any]) -> str | None:
    ids = doc.get("ids")
    if not isinstance(ids, list):
        return "ids must be a list"
    for i, item_id in enumerate(ids):
        if not str(item_id or "").strip():
            return f"ids[{i}] must be a non-empty string"
    overrides = doc.get("store_overrides")
    if overrides is not None:
        if not isinstance(overrides, dict):
            return "store_overrides must be an object"
        for key, val in overrides.items():
            if not str(val or "").strip():
                return f"store_overrides[{key}] must be a non-empty string"
    field_overrides = doc.get("field_overrides")
    if field_overrides is not None:
        if not isinstance(field_overrides, dict):
            return "field_overrides must be an object"
        allowed = {"title", "claim_url", "claim_urls", "ends_at"}
        for key, val in field_overrides.items():
            if not isinstance(val, dict):
                return f"field_overrides[{key}] must be an object"
            for field, field_val in val.items():
                if field not in allowed:
                    return f"field_overrides[{key}] unknown key {field!r}"
                if field in ("title", "claim_url") and not str(field_val or "").strip():
                    return f"field_overrides[{key}][{field}] must be a non-empty string"
                if field == "claim_url" and not _is_safe_http_url(str(field_val or "")):
                    return f"field_overrides[{key}][claim_url] must start with http:// or https://"
                if field == "claim_urls":
                    if not isinstance(field_val, dict):
                        return f"field_overrides[{key}][claim_urls] must be an object"
                    cleaned = normalize_claim_urls(field_val)
                    if not cleaned:
                        return (
                            f"field_overrides[{key}][claim_urls] needs at least one "
                            f"http(s) ios or android URL"
                        )
                if field == "ends_at" and field_val is not None and not str(field_val).strip():
                    return f"field_overrides[{key}][ends_at] must be a non-empty string"
    dismissed = doc.get("dismissed")
    if dismissed is not None:
        if not isinstance(dismissed, list):
            return "dismissed must be a list"
        for i, item_id in enumerate(dismissed):
            if not str(item_id or "").strip():
                return f"dismissed[{i}] must be a non-empty string"
    blocked = doc.get("blocked")
    if blocked is not None:
        if not isinstance(blocked, list):
            return "blocked must be a list"
        for i, item_id in enumerate(blocked):
            if not str(item_id or "").strip():
                return f"blocked[{i}] must be a non-empty string"
    premium_only_ids = doc.get("premium_only_ids")
    if premium_only_ids is not None:
        if not isinstance(premium_only_ids, list):
            return "premium_only_ids must be a list"
        for i, item_id in enumerate(premium_only_ids):
            if not str(item_id or "").strip():
                return f"premium_only_ids[{i}] must be a non-empty string"
    dupe_splits = doc.get("dupe_splits")
    if dupe_splits is not None:
        if not isinstance(dupe_splits, list):
            return "dupe_splits must be a list"
        for i, pair in enumerate(dupe_splits):
            if not isinstance(pair, list) or len(pair) < 2:
                return f"dupe_splits[{i}] must be a list of at least two ids"
    return None


def handle_internal_jobs_get(handler: SimpleHTTPRequestHandler) -> None:
    s = _srv()
    jobs = [
        {
            "key": key,
            "label": spec["label"],
            "group": spec.get("group", "internal"),
            "description": spec.get("description", ""),
            "options": spec.get("options") or {},
        }
        for key, spec in s.INTERNAL_JOBS.items()
    ]
    s._send_json(handler, HTTPStatus.OK, {"jobs": jobs})


def handle_internal_submit(handler: SimpleHTTPRequestHandler, key: str) -> None:
    s = _srv()
    if key not in s.INTERNAL_JOBS:
        s._send_json(handler, HTTPStatus.NOT_FOUND, {"error": f"unknown internal job: {key}"})
        return
    payload, err = s._read_json_body(handler)
    if err == "empty body":
        payload = {}
    elif err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": err})
        return
    assert payload is not None
    args_in = payload.get("args") or {}
    if not isinstance(args_in, dict):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "args must be an object"})
        return
    try:
        extra = s.validate_internal_args(s.INTERNAL_JOBS[key], args_in)
    except ValueError as exc:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        return
    if key == "buildClaims":
        from shared.claims_sync import ClaimsSyncError, assert_claims_clone_ready

        try:
            assert_claims_clone_ready(s.data_root())
        except ClaimsSyncError as exc:
            s._send_json(handler, HTTPStatus.CONFLICT, {"error": str(exc)})
            return
        except (OSError, subprocess.TimeoutExpired) as exc:
            s._send_json(handler, HTTPStatus.BAD_GATEWAY, {"ok": False, "error": str(exc)})
            return
    try:
        run = s.MANAGER.submit_internal(key, extra)
    except ValueError as exc:
        s._send_json(handler, HTTPStatus.CONFLICT, {"error": str(exc)})
        return
    s._send_json(
        handler,
        HTTPStatus.ACCEPTED,
        {
            "run_id": run.id,
            "key": run.key,
            "label": run.label,
            "status": run.status,
        },
    )


def handle_internal_free_claims_enrich(handler: SimpleHTTPRequestHandler) -> None:
    s = _srv()
    payload, err = s._read_json_body(handler)
    if err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": err})
        return
    assert payload is not None
    items = payload.get("items")
    if not isinstance(items, list):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "items must be a list"})
        return
    too_large = s._admin_list_too_large(
        items, cap=s.MAX_ADMIN_ENRICH_BATCH, label="enrich items",
    )
    if too_large:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": too_large})
        return
    from fetchers.build_free_claims import (
        _build_cover_lookup,
        _enrich_item,
        merge_enriched_items_into_auto_feed,
        merge_enriched_items_into_input_feed,
    )

    cover_lookup = _build_cover_lookup(
        [raw for raw in items if isinstance(raw, dict)]
    )
    last_call = [0.0]
    enriched: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            enriched.append({})
            continue
        enriched.append(
            _enrich_item(raw, last_call, cover_lookup, upgrade_covers=True)
        )

    root = s.data_root()
    auto_path = root / s.FREE_CLAIMS_AUTO_PATH
    selected_scrape = _scrape_path(s, root)
    if selected_scrape.resolve() != auto_path.resolve():
        from fetchers.build_free_claims import _seed_local_scrape

        _seed_local_scrape(root, auto_path, selected_scrape)
    input_path = root / s.FREE_CLAIMS_INPUT_PATH
    auto_doc = s._read_optional_json(auto_path) or {}
    input_doc = s._read_optional_json(input_path) or {}
    auto_ids = {
        str(it.get("id") or "").strip()
        for it in (auto_doc.get("items") or [])
        if isinstance(it, dict) and str(it.get("id") or "").strip()
    }
    manual_ids = {
        str(it.get("id") or "").strip()
        for it in (input_doc.get("items") or [])
        if isinstance(it, dict) and str(it.get("id") or "").strip()
    }
    to_persist_auto = [
        row for row in enriched
        if isinstance(row, dict) and str(row.get("id") or "").strip() in auto_ids
    ]
    to_persist_manual = [
        row for row in enriched
        if isinstance(row, dict) and str(row.get("id") or "").strip() in manual_ids
    ]
    persisted_auto = merge_enriched_items_into_auto_feed(auto_path, to_persist_auto)
    persisted_manual = merge_enriched_items_into_input_feed(input_path, to_persist_manual)

    s._send_json(
        handler,
        HTTPStatus.OK,
        {
            "items": enriched,
            "count": len(enriched),
            "persisted": persisted_auto + persisted_manual,
            "persisted_auto": persisted_auto,
            "persisted_manual": persisted_manual,
        },
    )


def handle_internal_free_claims_preview(handler: SimpleHTTPRequestHandler) -> None:
    s = _srv()
    payload, err = s._read_json_body(handler)
    if err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": err})
        return
    assert payload is not None
    manual_items = payload.get("manual_items")
    auto_items = payload.get("auto_items")
    approved = payload.get("approved_ids")
    if manual_items is not None and not isinstance(manual_items, list):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "manual_items must be a list"})
        return
    if auto_items is not None and not isinstance(auto_items, list):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "auto_items must be a list"})
        return
    if approved is not None and not isinstance(approved, list):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "approved_ids must be a list"})
        return
    dismissed = payload.get("dismissed")
    if dismissed is not None and not isinstance(dismissed, list):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "dismissed must be a list"})
        return
    blocked = payload.get("blocked")
    if blocked is not None and not isinstance(blocked, list):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "blocked must be a list"})
        return
    premium_only = payload.get("premium_only_ids")
    if premium_only is not None and not isinstance(premium_only, list):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "premium_only_ids must be a list"})
        return
    dismissed_keys = payload.get("dismissed_keys")
    if dismissed_keys is not None and not isinstance(dismissed_keys, list):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "dismissed_keys must be a list"})
        return

    root = s.data_root()
    if manual_items is None:
        manual_doc = s._read_optional_json(root / s.FREE_CLAIMS_INPUT_PATH) or {}
        manual_items = manual_doc.get("items") or []
    if auto_items is None:
        auto_doc = s._read_optional_json(_scrape_path(s, root)) or {}
        auto_items = auto_doc.get("items") or []
    if approved is None:
        approved_doc = s._read_optional_json(_approved_path(s, root)) or {}
        approved = approved_doc.get("ids") or []

    store_overrides = payload.get("store_overrides")
    if store_overrides is None:
        approved_doc = s._read_optional_json(_approved_path(s, root)) or {}
        store_overrides = approved_doc.get("store_overrides") or {}
    field_overrides = payload.get("field_overrides")
    if field_overrides is None:
        approved_doc = s._read_optional_json(_approved_path(s, root)) or {}
        field_overrides = approved_doc.get("field_overrides") or {}
    if dismissed is None:
        approved_doc = s._read_optional_json(_approved_path(s, root)) or {}
        dismissed = approved_doc.get("dismissed") or []
    if blocked is None:
        approved_doc = s._read_optional_json(_approved_path(s, root)) or {}
        blocked = approved_doc.get("blocked") or []
    premium_only_ids_payload = payload.get("premium_only_ids")
    if premium_only_ids_payload is None:
        approved_doc = s._read_optional_json(_approved_path(s, root)) or {}
        premium_only_ids_payload = approved_doc.get("premium_only_ids") or []

    if not isinstance(store_overrides, dict):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "store_overrides must be an object"})
        return
    if not isinstance(field_overrides, dict):
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "field_overrides must be an object"})
        return

    manual_list = [it for it in (manual_items or []) if isinstance(it, dict)]
    auto_list = [it for it in (auto_items or []) if isinstance(it, dict)]
    for label, lst in (("manual_items", manual_list), ("auto_items", auto_list)):
        too_large = s._admin_list_too_large(lst, cap=s.MAX_ADMIN_CLAIM_ITEMS, label=label)
        if too_large:
            s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": too_large})
            return

    from fetchers.build_free_claims import preview_publish_items, require_manual_approval_enabled
    from shared.claims_history import (
        load_history,
        load_origin_main_feed,
        merge_history,
        newest_published_rows,
        reconcile_first_seen,
    )

    remote_feed = load_origin_main_feed(root)
    live_items = list(
        newest_published_rows(
            [root / s.FREE_CLAIMS_BUILT_PATH, root / "curated" / "free_claims.fallback.json"],
            remote_feed,
        ).values()
    )
    preview_history, _, _ = load_history(
        root,
        root / s.FREE_CLAIMS_AUTO_PATH,
        published=[root / s.FREE_CLAIMS_BUILT_PATH, root / "curated" / "free_claims.fallback.json"],
        include_git=False,
        strict=False,
    )
    if remote_feed is not None:
        preview_history = merge_history([{"items": list(preview_history.values())}, remote_feed])
    auto_list = reconcile_first_seen(auto_list, preview_history, fill_missing=False)
    manual_list = reconcile_first_seen(manual_list, preview_history, fill_missing=True)

    approved_ids = {
        str(item_id).strip()
        for item_id in approved
        if str(item_id).strip()
    }
    clean_store: dict[str, str] = {}
    for key, val in store_overrides.items():
        k = str(key).strip()
        v = str(val or "").strip().lower()
        if k and v:
            clean_store[k] = v
    dismissed_ids = {
        str(item_id).strip()
        for item_id in (dismissed or [])
        if str(item_id).strip()
    }
    blocked_ids = {
        str(item_id).strip()
        for item_id in (blocked or [])
        if str(item_id).strip()
    }
    dismissed_ids |= blocked_ids
    premium_only_ids = {
        str(item_id).strip()
        for item_id in (premium_only_ids_payload or [])
        if str(item_id).strip()
    }

    items = preview_publish_items(
        manual_items=manual_list,
        auto_items_all=auto_list,
        approved_ids=approved_ids,
        store_overrides=clean_store,
        field_overrides={
            str(k).strip(): v
            for k, v in field_overrides.items()
            if str(k).strip() and isinstance(v, dict)
        },
        dismissed_ids=dismissed_ids,
        live_items=live_items,
        dismissed_keys=set(dismissed_keys or []),
        premium_only_ids=premium_only_ids,
        require_manual_approval=require_manual_approval_enabled(),
        dupe_splits=payload.get("dupe_splits")
        if isinstance(payload.get("dupe_splits"), list)
        else (s._read_optional_json(_approved_path(s, root)) or {}).get("dupe_splits"),
    )
    from fetchers.build_free_claims import GAMERPOWER_ATTRIBUTION

    attribution = (
        [GAMERPOWER_ATTRIBUTION]
        if any(item.get("source") == "gamerpower" for item in items)
        else []
    )
    s._send_json(
        handler,
        HTTPStatus.OK,
        {"items": items, "count": len(items), "attribution": attribution},
    )


def handle_internal_free_claims_get(handler: SimpleHTTPRequestHandler) -> None:
    s = _srv()
    from urllib.parse import parse_qs, urlsplit

    query = parse_qs(urlsplit(getattr(handler, "path", "") or "").query)
    if query.get("runs") == ["1"]:
        s._send_json(handler, HTTPStatus.OK, s.MANAGER.claims_status())
        return
    root = s.data_root()
    approved_doc = s._read_optional_json(_approved_path(s, root)) or {}
    approved_ids = approved_doc.get("ids") or []
    if not isinstance(approved_ids, list):
        approved_ids = []
    store_overrides = approved_doc.get("store_overrides")
    if not isinstance(store_overrides, dict):
        store_overrides = {}
    field_overrides = approved_doc.get("field_overrides")
    if not isinstance(field_overrides, dict):
        field_overrides = {}
    dismissed = approved_doc.get("dismissed")
    if not isinstance(dismissed, list):
        dismissed = []
    blocked = approved_doc.get("blocked")
    if not isinstance(blocked, list):
        blocked = []
    premium_only_ids = approved_doc.get("premium_only_ids")
    if not isinstance(premium_only_ids, list):
        premium_only_ids = []
    dismissed_keys = approved_doc.get("dismissed_keys")
    if not isinstance(dismissed_keys, list):
        dismissed_keys = []
    from fetchers.build_free_claims import normalize_dupe_splits
    from shared.claims_decisions import load_auto_decisions
    from shared.claims_dedupe import group_claims
    from shared.claims_paths import resolve_auto_decisions_path

    dupe_splits = normalize_dupe_splits(approved_doc.get("dupe_splits"))
    auto_doc = s._read_optional_json(_scrape_path(s, root))
    auto_items = [
        it for it in ((auto_doc or {}).get("items") or []) if isinstance(it, dict)
    ]
    dupe_groups = [g.to_dict() for g in group_claims(auto_items, splits=dupe_splits)]
    auto_dec = load_auto_decisions(resolve_auto_decisions_path(root))
    auto_approved = [
        str(x).strip() for x in (auto_dec.get("approve") or []) if str(x).strip()
    ]
    auto_dismissed = [
        str(x).strip() for x in (auto_dec.get("dismiss") or []) if str(x).strip()
    ]
    s._send_json(
        handler,
        HTTPStatus.OK,
        {
            "input": s._read_optional_json(root / s.FREE_CLAIMS_INPUT_PATH) or {"items": []},
            "auto": auto_doc,
            "dupe_groups": dupe_groups,
            "dupe_splits": dupe_splits,
            "approved": approved_ids,
            "auto_approved": auto_approved,
            "auto_dismissed": auto_dismissed,
            "store_overrides": store_overrides,
            "field_overrides": field_overrides,
            "dismissed": dismissed,
            "dismissed_keys": dismissed_keys,
            "blocked": blocked,
            "premium_only_ids": premium_only_ids,
            "built": s._read_optional_json(root / s.FREE_CLAIMS_BUILT_PATH),
        },
    )


def handle_internal_free_claims_put(handler: SimpleHTTPRequestHandler) -> None:
    s = _srv()
    from shared.safe_write import safe_write_text

    payload, err = s._read_json_body(handler)
    if err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": err})
        return
    assert payload is not None
    validation_err = validate_free_claims_payload(payload)
    if validation_err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": validation_err})
        return
    out_path = s._resolve_contained_data_path(s.FREE_CLAIMS_INPUT_PATH)
    if out_path is None:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "invalid free-claims input path"})
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    safe_write_text(
        out_path,
        json.dumps(payload, indent=2, ensure_ascii=False),
    )
    s._send_json(handler, HTTPStatus.OK, {"ok": True, "items": len(payload.get("items") or [])})


def handle_internal_free_claims_approved_put(handler: SimpleHTTPRequestHandler) -> None:
    s = _srv()
    from shared.safe_write import safe_write_text

    payload, err = s._read_json_body(handler)
    if err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": err})
        return
    assert payload is not None
    validation_err = validate_approved_payload(payload)
    if validation_err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": validation_err})
        return
    from fetchers.build_free_claims import parse_approved_put_payload, prepare_approved_document

    parsed = parse_approved_put_payload(payload)
    root = s.data_root()
    if "dupe_splits" not in payload:
        prior_doc = s._read_optional_json(_approved_path(s, root)) or {}
        parsed["dupe_splits"] = prior_doc.get("dupe_splits") or []
    auto_doc = s._read_optional_json(_scrape_path(s, root)) or {}
    auto_items = [it for it in (auto_doc.get("items") or []) if isinstance(it, dict)]
    built_doc = s._read_optional_json(root / s.FREE_CLAIMS_BUILT_PATH) or {}
    prior_rows = {
        str(it.get("id") or "").strip(): it
        for it in (built_doc.get("items") or [])
        if isinstance(it, dict) and str(it.get("id") or "").strip()
    }
    out = prepare_approved_document(**parsed, auto_items=auto_items, prior_rows_by_id=prior_rows)
    out_path = _approved_path(s, s.data_root())
    out_path.parent.mkdir(parents=True, exist_ok=True)
    from shared.claims_paths import approved_write_lock

    with approved_write_lock(out_path):
        safe_write_text(
            out_path,
            json.dumps(out, indent=2, ensure_ascii=False),
        )
    s._send_json(handler, HTTPStatus.OK, {"ok": True, "ids": len(out.get("ids") or [])})


def handle_internal_free_claims_sync(handler: SimpleHTTPRequestHandler) -> None:
    """Commit + push claims/ in the sibling baklog-internal clone."""
    s = _srv()
    from shared.claims_run_state import ClaimsRunStateError
    from shared.claims_sync import (
        ClaimsSyncError,
        assert_claims_clone_ready,
        pull_claims_decisions,
        sync_claims_decisions,
    )

    payload, err = s._read_json_body(handler)
    if err:
        payload = {}
    payload = payload or {}
    message = str(payload.get("message") or "").strip()[:200]
    prepare = payload.get("prepare") is True
    for_publish = payload.get("for_publish") is True
    try:
        with s.MANAGER.claims_publish_guard(publish=prepare or for_publish):
            root = s.data_root()
            if prepare:
                result = pull_claims_decisions(root)
                # Rebase can exit 0 and still leave autostash conflicts in the index.
                assert_claims_clone_ready(root)
            else:
                if for_publish:
                    from shared import claims_feed_publish

                    try:
                        claims_feed_publish.validate_publish_candidate(root)
                    except ClaimsSyncError:
                        claims_feed_publish._disable_open_feed_automerge(
                            subprocess.run, claims_feed_publish._public_repo_slug()
                        )
                        raise
                result = sync_claims_decisions(
                    root,
                    message=message or "claims: owner decisions from admin",
                )
    except ClaimsRunStateError as exc:
        s._send_json(handler, HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
        return
    except ClaimsSyncError as exc:
        s._send_json(handler, HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
        return
    except (OSError, subprocess.TimeoutExpired) as exc:
        s._send_json(handler, HTTPStatus.BAD_GATEWAY, {"ok": False, "error": str(exc)})
        return
    s._send_json(handler, HTTPStatus.OK, {"ok": True, **result})


def handle_internal_free_claims_dispatch(handler: SimpleHTTPRequestHandler) -> None:
    """Push the local built free-claims feed to the sticky refresh PR."""
    s = _srv()
    from shared.claims_feed_publish import publish_public_feed
    from shared.claims_run_state import ClaimsRunStateError
    from shared.claims_sync import ClaimsSyncError

    try:
        with s.MANAGER.claims_publish_guard(publish=True):
            result = publish_public_feed(s.data_root())
    except ClaimsRunStateError as exc:
        s._send_json(handler, HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
        return
    except ClaimsSyncError as exc:
        s._send_json(handler, HTTPStatus.BAD_GATEWAY, {"ok": False, "error": str(exc)})
        return
    except (OSError, subprocess.TimeoutExpired) as exc:
        s._send_json(handler, HTTPStatus.BAD_GATEWAY, {"ok": False, "error": str(exc)})
        return
    s._send_json(handler, HTTPStatus.OK, {"ok": True, **result})


def _admin_sponsors_path(s):
    """Profile-scoped sponsors.json for the app; BAKLOG_SPONSORS_INPUT overrides."""
    import os

    if os.environ.get("BAKLOG_SPONSORS_INPUT", "").strip():
        return s._resolve_contained_data_path(s.SPONSORS_PATH)
    return s.sponsors_path()


def handle_internal_sponsors_get(handler: SimpleHTTPRequestHandler) -> None:
    s = _srv()
    path = _admin_sponsors_path(s)
    if path is None:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "invalid sponsors input path"})
        return
    s._send_json(
        handler,
        HTTPStatus.OK,
        {
            "input": s._read_optional_json(path) or {"items": []},
        },
    )


def handle_internal_sponsors_put(handler: SimpleHTTPRequestHandler) -> None:
    s = _srv()
    from shared.safe_write import safe_write_text
    from shared.sponsors_validate import validate_sponsors_payload

    payload, err = s._read_json_body(handler)
    if err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": err})
        return
    assert payload is not None
    validation_err = validate_sponsors_payload(payload)
    if validation_err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": validation_err})
        return
    out_path = _admin_sponsors_path(s)
    if out_path is None:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "invalid sponsors input path"})
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    safe_write_text(
        out_path,
        json.dumps(payload, indent=2, ensure_ascii=False),
    )
    if payload.get("version") == 2:
        count = len(payload.get("ads") or {})
    else:
        count = len(payload.get("items") or [])
    s._send_json(handler, HTTPStatus.OK, {"ok": True, "items": count, "ads": count})


def probe_import_health(module_name: str) -> dict:
    """Test whether a module can be imported; return ok + error string."""
    import importlib

    try:
        importlib.import_module(module_name)
        return {"module": module_name, "ok": True, "error": None}
    except Exception as exc:
        return {"module": module_name, "ok": False, "error": str(exc)}


def handle_internal_frozen_diag(handler: SimpleHTTPRequestHandler) -> None:
    """GET /api/internal/frozen-diag — return frozen-environment diagnostics.

    Only available when BAKLOG_ADMIN=1.
    """
    s = _srv()

    # Import health for known-problematic modules on frozen builds
    import_health = [
        probe_import_health("browser_cookie3"),
        probe_import_health("websocket"),
        probe_import_health("websocket._app"),
        probe_import_health("auth.cdp_browser"),
        probe_import_health("clients.battlenet_client"),
        probe_import_health("clients.amazon_web_client"),
        probe_import_health("shared.supabase_auth"),
    ]

    # Profile auth dir listing for each browser-based provider
    profile_auth_dirs = {}
    try:
        root = s.data_root()
        active = s.get_active_profile_id()
        if active:
            for provider in ("battlenet", "amazon", "nintendo", "epic", "gog", "humble"):
                pdir = root / "profiles" / active / "cache" / "auth" / "profiles" / provider
                if pdir.is_dir():
                    profile_auth_dirs[provider] = {
                        "exists": True,
                        "files": [str(f.name) for f in pdir.iterdir() if f.is_file()],
                    }
                else:
                    profile_auth_dirs[provider] = {"exists": False, "files": []}
    except Exception as exc:
        profile_auth_dirs = {"error": str(exc)}

    # Build info from install_paths
    from shared.install_paths import (
        bundle_root,
        data_root,
        frozen_bundle_dir,
        is_frozen,
        is_portable_frozen,
        runtime_label,
        serve_built_frontend,
    )

    diag = {
        "frozen": is_frozen(),
        "executable": str(sys.executable),
        "sys_path": list(sys.path),
        "bundle_root": str(bundle_root()),
        "data_root": str(data_root()),
        "frozen_bundle_dir": str(frozen_bundle_dir()),
        "portable": is_portable_frozen(),
        "runtime_label": runtime_label(),
        "serve_built_frontend": serve_built_frontend(),
        "platform": sys.platform,
        "python_version": sys.version,
        "import_health": import_health,
        "profile_auth_dirs": profile_auth_dirs,
    }

    s._send_json(handler, HTTPStatus.OK, diag)


def redact_discord_webhook_url(url: str) -> str:
    """Keep channel id visible; strip the token path segment for logs."""
    text = str(url or "").strip()
    marker = "/api/webhooks/"
    idx = text.find(marker)
    if idx < 0:
        return "(webhook)"
    rest = text[idx + len(marker) :]
    channel_id = rest.split("/", 1)[0].strip() or "?"
    return f"discord-webhook:{channel_id}"


def discord_webhook_urls_from_env() -> list[str]:
    """Parse BAKLOG_DISCORD_WEBHOOK_URLS (comma-separated https webhook URLs)."""
    import os

    raw = str(os.environ.get("BAKLOG_DISCORD_WEBHOOK_URLS") or "").strip()
    if not raw:
        return []
    out: list[str] = []
    for part in raw.split(","):
        url = part.strip()
        if url.startswith("https://discord.com/api/webhooks/") or url.startswith(
            "https://discordapp.com/api/webhooks/"
        ):
            out.append(url)
    return out


def handle_internal_discord_notify(handler: SimpleHTTPRequestHandler) -> None:
    """POST /api/internal/discord-notify — post claim alerts via env webhooks.

    Body: ``{"claims":[{"title":"...","claim_url":"...","store":"...","ends_at":"..."}]}``.
    Webhook URLs come from ``BAKLOG_DISCORD_WEBHOOK_URLS`` (never from the client).
    """
    import urllib.error
    import urllib.request

    s = _srv()
    payload, err = s._read_json_body(handler)
    if err:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": err})
        return
    assert payload is not None
    claims = payload.get("claims")
    if not isinstance(claims, list) or not claims:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": "claims must be a non-empty list"})
        return
    too_large = s._admin_list_too_large(claims, cap=20, label="claims")
    if too_large:
        s._send_json(handler, HTTPStatus.BAD_REQUEST, {"error": too_large})
        return

    webhooks = discord_webhook_urls_from_env()
    if not webhooks:
        s._send_json(
            handler,
            HTTPStatus.SERVICE_UNAVAILABLE,
            {
                "error": "discord_webhooks_unconfigured",
                "hint": "Set BAKLOG_DISCORD_WEBHOOK_URLS to comma-separated Discord webhook URLs",
            },
        )
        return

    sent = 0
    failures: list[dict[str, str]] = []
    for claim in claims:
        if not isinstance(claim, dict):
            failures.append({"error": "claim_not_object"})
            continue
        title = str(claim.get("title") or "").strip() or "Unknown"
        url = str(claim.get("claim_url") or "").strip()
        if not url:
            urls = claim.get("claim_urls")
            if isinstance(urls, dict):
                for key in ("ios", "android", "pc"):
                    candidate = str(urls.get(key) or "").strip()
                    if candidate:
                        url = candidate
                        break
                if not url:
                    for candidate in urls.values():
                        candidate = str(candidate or "").strip()
                        if candidate:
                            url = candidate
                            break
        if url and not _is_safe_http_url(url):
            failures.append({"title": title, "error": "invalid_claim_url"})
            continue
        msg = f"Free game - {title}, claim it here: {url}" if url else f"Free game - {title}"
        # Titles are scraped; a "@everyone" in one must not ping the server.
        body = json.dumps({"content": msg, "allowed_mentions": {"parse": []}}).encode("utf-8")
        for webhook in webhooks:
            label = redact_discord_webhook_url(webhook)
            try:
                req = urllib.request.Request(
                    webhook,
                    data=body,
                    headers={
                        "Content-Type": "application/json",
                        # Discord often 403s bare urllib without a UA.
                        "User-Agent": "BAKLOG-DiscordNotify/1.0 (+https://baklog.app)",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    if 200 <= int(resp.status) < 300:
                        sent += 1
                    else:
                        failures.append({"webhook": label, "error": f"http_{resp.status}"})
            except urllib.error.HTTPError as exc:
                failures.append({"webhook": label, "error": f"http_{exc.code}"})
            except Exception as exc:
                failures.append({"webhook": label, "error": type(exc).__name__})

    s._send_json(
        handler,
        HTTPStatus.OK if sent else HTTPStatus.BAD_GATEWAY,
        {"ok": sent > 0, "sent": sent, "failures": failures},
    )

