"""Opt-in Pro cloud mirror: schedule uploads, list/download, import into active profile."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from shared.entitlement import is_pro_background
from shared.mirror_artifacts import (
    is_allowed_relative,
    is_denied_relative,
)
from shared.mirror_artifacts import (
    mirrorable_relative_path as _artifact_rel,
)
from shared.mirror_session import get_mirror_session
from shared.pro_settings import read_pro_settings
from shared.profile_paths import PROFILES_DIR, ROOT, get_active_profile_id, profile_root
from shared.supabase_mirror import mirror_device_id

DEBOUNCE_SEC = 30.0
_FLUSH_POLL_SEC = 5.0
MIRROR_MAX_UPLOAD_BYTES = 25 * 1024 * 1024
# Inline regex so CodeQL sees a path-segment sanitizer at the sink (no / or \).
_PROFILE_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_lock = threading.Lock()
_pending: dict[str, dict[str, Any]] = {}
_worker_started = False
# Event.wait, not time.sleep: tests that patch time.sleep must not see the flush loop.
_flush_stop = threading.Event()


class MirrorProfileMismatch(ValueError):
    """Import requested a profile other than the active one."""


def _safe_profile_segment(profile_id: str) -> str:
    """Return a single path-safe profile id segment or raise ValueError."""
    pid = (profile_id or "").strip()
    if not _PROFILE_SEGMENT_RE.fullmatch(pid):
        raise ValueError(f"invalid profile id: {profile_id!r}")
    return pid


def start_flush_worker() -> None:
    global _worker_started
    with _lock:
        if _worker_started:
            return
        _worker_started = True
    thread = threading.Thread(target=_flush_loop, name="cloud-mirror-flush", daemon=True)
    thread.start()


def _flush_loop() -> None:
    while not _flush_stop.wait(_FLUSH_POLL_SEC):
        try:
            maybe_flush_mirror_uploads()
        except Exception as exc:  # noqa: BLE001
            if os.environ.get("BAKLOG_DEBUG"):
                print(f"[cloud_mirror] flush loop error: {exc!r}", file=sys.stderr)


def mirrorable_relative_path(path: Path, *, profile_id: str | None = None) -> str | None:
    pid = profile_id if profile_id is not None else get_active_profile_id()
    root = profile_root(profile_id=pid)
    return _artifact_rel(path, profile_root=root)


def mirror_upload_allowed(*, profile_id: str | None = None) -> bool:
    from shared.pro_capabilities import capability_registry_status

    # Opt-in must be on; capability is live in the registry.
    if capability_registry_status("cloud_sync_mirror") != "live":
        return False
    if not is_pro_background():
        return False
    settings = read_pro_settings(profile_id=profile_id)
    return bool(settings.get("cloudMirrorEnabled"))


def mirror_read_allowed(*, authorization: str | None) -> bool:
    from shared.entitlement import pro_features_unlocked
    from shared.supabase_auth import auth_enabled

    if not auth_enabled():
        return False
    return pro_features_unlocked(authorization)


def schedule_mirror_upload(path: Path, *, profile_id: str | None = None) -> None:
    pid = profile_id if profile_id is not None else get_active_profile_id()
    rel = mirrorable_relative_path(path, profile_id=pid)
    if rel is None:
        return
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    if size > MIRROR_MAX_UPLOAD_BYTES:
        _save_mirror_upload_state(pid, {rel: "too_large"})
        if os.environ.get("BAKLOG_DEBUG"):
            print(
                f"[cloud_mirror] skip {rel}: {size} bytes exceeds {MIRROR_MAX_UPLOAD_BYTES}",
                file=sys.stderr,
            )
        return
    now = time.time()
    with _lock:
        entry = _pending.setdefault(pid, {"paths": set(), "flush_at": now + DEBOUNCE_SEC})
        paths = entry["paths"]
        if not isinstance(paths, set):
            paths = set(paths)
            entry["paths"] = paths
        paths.add(rel)
        entry["flush_at"] = now + DEBOUNCE_SEC


def maybe_flush_mirror_uploads(*, force: bool = False) -> None:
    now = time.time()
    due: list[tuple[str, set[str]]] = []
    with _lock:
        for pid, entry in list(_pending.items()):
            flush_at = float(entry.get("flush_at") or 0)
            paths = entry.get("paths") or set()
            if not paths:
                _pending.pop(pid, None)
                continue
            if force or now >= flush_at:
                due.append((pid, set(paths)))
                _pending.pop(pid, None)
    for pid, paths in due:
        _flush_profile_uploads(pid, paths)


def discover_local_mirror_paths(*, profile_id: str | None = None) -> list[Path]:
    """Allowlisted on-disk catalog/personal files for the active (or given) profile."""
    pid = profile_id if profile_id is not None else get_active_profile_id()
    root = profile_root(profile_id=pid)
    found: list[Path] = []
    try:
        for path in sorted(root.glob("games_*.json")):
            if path.is_file() and mirrorable_relative_path(path, profile_id=pid):
                found.append(path)
        itad = root / "itad_prices.json"
        if itad.is_file() and mirrorable_relative_path(itad, profile_id=pid):
            found.append(itad)
        personal = root / "data" / "personal.json"
        if personal.is_file() and mirrorable_relative_path(personal, profile_id=pid):
            found.append(personal)
    except OSError:
        return []
    return found


def sync_mirror_now(
    *, profile_id: str | None = None, authorization: str | None = None
) -> dict[str, Any]:
    """Upload all local allowlisted artifacts immediately (Connections Sync now)."""
    from shared.mirror_session import note_authenticated_mirror_session
    from shared.supabase_auth import auth_enabled

    pid = profile_id if profile_id is not None else get_active_profile_id()
    if authorization:
        note_authenticated_mirror_session(authorization)
    if not auth_enabled():
        raise PermissionError("Sign in required")
    if not mirror_upload_allowed(profile_id=pid):
        raise PermissionError("Cloud sync is not available")
    if get_mirror_session() is None:
        raise PermissionError("Sign in required")

    paths = discover_local_mirror_paths(profile_id=pid)
    rels: set[str] = set()
    pre_status: dict[str, str] = {}
    for path in paths:
        rel = mirrorable_relative_path(path, profile_id=pid)
        if not rel:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > MIRROR_MAX_UPLOAD_BYTES:
            pre_status[rel] = "too_large"
            continue
        rels.add(rel)
    if pre_status:
        _save_mirror_upload_state(pid, pre_status)
    flush = _flush_profile_uploads(pid, rels) if rels else {"uploaded": {}, "errors": []}
    uploaded = dict(flush.get("uploaded") or {})
    uploaded.update(pre_status)
    errors = list(flush.get("errors") or [])
    return {
        "ok": not errors and not any(s == "error" for s in uploaded.values()),
        "scheduled": sorted(rels),
        "uploaded": uploaded,
        "errors": errors,
        "localUploadState": read_mirror_upload_state(profile_id=pid),
    }


def _mirror_state_path(profile_id: str) -> Path:
    """Resolve mirror upload state under profiles/<id>/cache/runs/."""
    pid = _safe_profile_segment(profile_id)
    base = PROFILES_DIR.resolve()
    path = (base / pid / "cache" / "runs" / "mirror_upload_state.json").resolve()
    if not path.is_relative_to(base):
        raise ValueError("mirror state path escapes profiles dir")
    return path


def read_mirror_upload_state(*, profile_id: str | None = None) -> dict[str, Any]:
    """Read local upload status for a profile (defaults to active; never remote-only ids)."""
    try:
        pid = _safe_profile_segment(
            profile_id if profile_id is not None else get_active_profile_id()
        )
    except ValueError:
        return {"artifacts": {}, "last_upload_at": None, "device_id": None}
    try:
        doc = json.loads(_mirror_state_path(pid).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {"artifacts": {}, "last_upload_at": None, "device_id": None}
    if not isinstance(doc, dict):
        return {"artifacts": {}, "last_upload_at": None, "device_id": None}
    artifacts = doc.get("artifacts")
    if not isinstance(artifacts, dict):
        artifacts = {}
    return {
        "artifacts": artifacts,
        "last_upload_at": doc.get("last_upload_at"),
        "device_id": doc.get("device_id"),
    }


def _save_mirror_upload_state(profile_id: str, uploaded: dict[str, str]) -> None:
    if not uploaded:
        return
    from shared.safe_write import atomic_write_text

    try:
        pid = _safe_profile_segment(profile_id)
    except ValueError:
        return
    path = _mirror_state_path(pid)
    with _lock:
        state = read_mirror_upload_state(profile_id=pid)
        artifacts = dict(state.get("artifacts") or {})
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        for rel, status in uploaded.items():
            artifacts[rel] = {"status": status, "uploaded_at": now}
        doc = {
            "artifacts": artifacts,
            "last_upload_at": now,
            "device_id": mirror_device_id(),
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(path, json.dumps(doc, indent=2) + "\n")
        except OSError:
            pass


def _clear_mirror_upload_state(profile_id: str) -> None:
    """Wipe local upload-status cache after remote clear (does not touch catalogs)."""
    from shared.safe_write import atomic_write_text

    try:
        pid = _safe_profile_segment(profile_id)
    except ValueError:
        return
    path = _mirror_state_path(pid)
    doc = {"artifacts": {}, "last_upload_at": None, "device_id": None}
    # Same lock as the upload worker: atomic_write_text shares one .tmp path, and a
    # debounced upload queued before the clear must not re-upload right after it.
    with _lock:
        _pending.pop(pid, None)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(path, json.dumps(doc, indent=2) + "\n")
        except OSError:
            pass


def _looks_like_account_profile_id(profile_id: str) -> bool:
    try:
        uuid.UUID(str(profile_id))
        return True
    except ValueError:
        return False


def _flush_profile_uploads(profile_id: str, paths: set[str]) -> dict[str, Any]:
    empty: dict[str, Any] = {"uploaded": {}, "errors": []}
    try:
        pid = _safe_profile_segment(profile_id)
    except ValueError:
        return empty
    if not mirror_upload_allowed(profile_id=pid):
        return {"uploaded": {}, "errors": ["Cloud sync is not available"]}
    from shared.supabase_auth import auth_enabled

    if not auth_enabled():
        return {"uploaded": {}, "errors": ["Sign in required"]}
    session = get_mirror_session()
    if session is None:
        if os.environ.get("BAKLOG_DEBUG"):
            print("[cloud_mirror] skip upload: no cached bearer session", file=sys.stderr)
        return {"uploaded": {}, "errors": ["Sign in required"]}
    user_id, bearer = session
    # Account profiles are keyed by Supabase user id — never upload under another account.
    if _looks_like_account_profile_id(pid) and pid != user_id:
        if os.environ.get("BAKLOG_DEBUG"):
            print(
                f"[cloud_mirror] skip upload: profile {pid!r} != session user {user_id!r}",
                file=sys.stderr,
            )
        return {
            "uploaded": {},
            "errors": [f"profile {pid!r} does not match signed-in account"],
        }
    from shared.supabase_mirror import upload_mirror_object, upsert_mirror_snapshot_row

    root = profile_root(profile_id=pid).resolve()
    allowed = (PROFILES_DIR.resolve(), Path(ROOT).resolve())
    if not any(root == base or root.is_relative_to(base) for base in allowed):
        return empty
    uploaded: dict[str, str] = {}
    errors: list[str] = []
    device = mirror_device_id()
    for rel in sorted(paths):
        if not is_allowed_relative(rel) or is_denied_relative(rel):
            continue
        file_path = (root / rel).resolve()
        if not file_path.is_relative_to(root):
            continue
        try:
            body = file_path.read_bytes()
        except OSError as exc:
            errors.append(f"{rel}: read failed ({exc})")
            continue
        if len(body) > MIRROR_MAX_UPLOAD_BYTES:
            uploaded[rel] = "too_large"
            continue
        try:
            upload_mirror_object(
                user_id=user_id, profile_id=pid, artifact_path=rel, body=body, bearer_token=bearer
            )
            upsert_mirror_snapshot_row(
                user_id=user_id,
                profile_id=pid,
                artifact_path=rel,
                byte_size=len(body),
                bearer_token=bearer,
                device_id=device,
            )
            uploaded[rel] = "ok"
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{rel}: {exc}")
            uploaded[rel] = "error"
    _save_mirror_upload_state(pid, uploaded)
    if os.environ.get("BAKLOG_DEBUG"):
        payload = {"profile_id": pid, "uploaded": sorted(uploaded.keys()), "errors": errors}
        print(f"[cloud_mirror] upload flush: {json.dumps(payload)}", file=sys.stderr, flush=True)
    return {"uploaded": uploaded, "errors": errors}


def list_remote_mirror_artifacts(*, authorization: str, profile_id: str | None = None) -> list[dict[str, Any]]:
    from shared.supabase_auth import verify_bearer_user
    from shared.supabase_mirror import list_mirror_artifacts

    user = verify_bearer_user(authorization)
    if not user:
        raise PermissionError("invalid session")
    user_id = str(user.get("id") or "")
    if profile_id is not None:
        from shared.profile_paths import normalize_profile_id

        pid = normalize_profile_id(profile_id)
    else:
        pid = get_active_profile_id()
    token = _bearer_token(authorization)
    rows = list_mirror_artifacts(user_id=user_id, profile_id=pid, bearer_token=token)
    out: list[dict[str, Any]] = []
    for row in rows:
        name = str(row.get("name") or "").strip().lstrip("/")
        if not name or name.endswith("/"):
            continue
        if not is_allowed_relative(name):
            continue
        out.append(
            {
                "path": name,
                "profile": pid,
                "id": row.get("id"),
                "updated_at": row.get("updated_at"),
                "metadata": row.get("metadata"),
            }
        )
    out.sort(key=lambda item: item.get("path") or "")
    return out


def list_remote_mirror_profile_ids(*, authorization: str) -> list[str]:
    """List cloud profile folder ids for the signed-in user."""
    from shared.supabase_auth import verify_bearer_user
    from shared.supabase_mirror import list_mirror_profile_ids

    user = verify_bearer_user(authorization)
    if not user:
        raise PermissionError("invalid session")
    user_id = str(user.get("id") or "")
    token = _bearer_token(authorization)
    return list_mirror_profile_ids(user_id=user_id, bearer_token=token)


def prefer_mirror_source_profile(
    profiles: list[str],
    *,
    active_profile_id: str | None = None,
    user_id: str | None = None,
) -> str | None:
    """Pick a default cloud source: active, then account uuid, then default."""
    ids = [str(p).strip() for p in (profiles or []) if str(p).strip()]
    if not ids:
        return None
    active = (active_profile_id or "").strip()
    uid = (user_id or "").strip()
    if active and active in ids:
        return active
    if uid and uid in ids:
        return uid
    if "default" in ids:
        return "default"
    return ids[0]


def download_remote_mirror_artifact(
    *, authorization: str, artifact_path: str, profile_id: str | None = None
) -> bytes:
    from shared.supabase_auth import verify_bearer_user
    from shared.supabase_mirror import download_mirror_object

    pid = profile_id if profile_id is not None else get_active_profile_id()
    if profile_id is not None:
        from shared.profile_paths import normalize_profile_id

        pid = normalize_profile_id(profile_id)
    rel = str(artifact_path or "").strip().lstrip("/")
    if not is_allowed_relative(rel):
        raise ValueError("artifact not allowed")
    user = verify_bearer_user(authorization)
    if not user:
        raise PermissionError("invalid session")
    user_id = str(user.get("id") or "")
    token = _bearer_token(authorization)
    return download_mirror_object(user_id=user_id, profile_id=pid, artifact_path=rel, bearer_token=token)


def clear_remote_mirror_profile(
    *,
    authorization: str,
    profile_id: str | None = None,
) -> dict[str, Any]:
    """Delete Storage objects + snapshot rows for one cloud profile folder.

    Credentials and local profile files are never touched. Defaults to the
    active local profile id when ``profile_id`` is omitted.
    """
    from shared.supabase_auth import verify_bearer_user
    from shared.supabase_mirror import (
        delete_mirror_objects,
        delete_mirror_snapshot_rows,
        list_mirror_artifacts,
    )

    user = verify_bearer_user(authorization)
    if not user:
        raise PermissionError("invalid session")
    user_id = str(user.get("id") or "")
    if profile_id is not None:
        from shared.profile_paths import normalize_profile_id

        pid = normalize_profile_id(profile_id)
    else:
        pid = get_active_profile_id()
    token = _bearer_token(authorization)
    rows = list_mirror_artifacts(user_id=user_id, profile_id=pid, bearer_token=token)
    paths: list[str] = []
    for row in rows:
        name = str(row.get("name") or "").strip().lstrip("/")
        if not name:
            continue
        # Only delete allowlisted mirror artifacts (never secrets / stray keys).
        if not is_allowed_relative(name):
            continue
        paths.append(name)
    deleted: list[str] = []
    if paths:
        # Batch deletes to keep request bodies modest.
        batch_size = 50
        for i in range(0, len(paths), batch_size):
            chunk = paths[i : i + batch_size]
            deleted.extend(
                delete_mirror_objects(
                    user_id=user_id,
                    profile_id=pid,
                    artifact_paths=chunk,
                    bearer_token=token,
                )
            )
        delete_mirror_snapshot_rows(
            user_id=user_id,
            profile_id=pid,
            bearer_token=token,
            artifact_paths=deleted or paths,
        )
    else:
        # Still wipe snapshot metadata for the folder if Storage was already empty.
        delete_mirror_snapshot_rows(user_id=user_id, profile_id=pid, bearer_token=token)

    if pid == get_active_profile_id():
        _clear_mirror_upload_state(pid)

    return {
        "ok": True,
        "profile": pid,
        "deleted": deleted,
        "count": len(deleted),
    }


def _bearer_token(authorization: str) -> str:
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise PermissionError("missing bearer token")
    token = parts[1].strip()
    if not token:
        raise PermissionError("missing bearer token")
    return token


def _parse_mirror_json(body: bytes, artifact_path: str) -> Any:
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{artifact_path}: invalid JSON") from exc


def _validate_mirror_staged_doc(rel: str, doc: Any, *, allow_empty_catalogs: bool) -> None:
    from shared.server_catalog_import import is_allowed_catalog_filename, validate_catalog_doc

    if rel == "data/personal.json":
        if not isinstance(doc, dict):
            raise ValueError(f"{rel}: must be a JSON object")
        return
    if is_allowed_catalog_filename(rel):
        validate_catalog_doc(rel, doc)
        if allow_empty_catalogs or rel == "itad_prices.json":
            return
        if rel.startswith("games_"):
            games = doc.get("games")
            if isinstance(games, list) and len(games) == 0:
                raise ValueError(f"{rel}: empty games list refused")
        return
    raise ValueError(f"unsupported mirror artifact: {rel}")


def _mirror_artifact_write_path(rel: str, *, profile_id: str) -> Path:
    from shared.profile_paths import catalog_path, personal_path

    if not is_allowed_relative(rel):
        raise ValueError(f"unsupported mirror artifact: {rel}")
    if rel == "data/personal.json":
        path = personal_path(profile_id=profile_id)
    else:
        from shared.server_catalog_import import is_allowed_catalog_filename

        if not is_allowed_catalog_filename(rel):
            raise ValueError(f"unsupported mirror artifact: {rel}")
        path = catalog_path(rel, profile_id=profile_id)
    root = profile_root(profile_id=profile_id).resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"path escapes profile root: {rel}")
    return path


_GAME_ID_FIELDS = (
    "id",
    "appid",
    "gog_id",
    "psn_id",
    "epic_catalog_id",
    "amazon_id",
    "application_id",
    "nintendo_id",
    "itch_id",
    "xbox_title_id",
    "battlenet_id",
    "ubisoft_id",
    "humble_id",
    "ea_id",
)


def _catalog_row_key(game: dict[str, Any]) -> str | None:
    store = str(game.get("store") or "steam").strip() or "steam"
    for field in _GAME_ID_FIELDS:
        val = game.get(field)
        if val is None:
            continue
        text = str(val).strip()
        if text:
            return f"{store}:{text}"
    return None


def _stable_row_fingerprint(row: Any) -> str:
    """Content hash for rows lacking store/id keys (stable across merge sides)."""
    try:
        payload = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        payload = repr(row)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _merge_map_remote_wins(local: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any]:
    """Union dict maps. Remote replaces overlapping keys; nested dicts merge field-wise."""
    out = dict(local)
    for key, remote_val in remote.items():
        local_val = out.get(key)
        if isinstance(local_val, dict) and isinstance(remote_val, dict):
            merged = dict(local_val)
            merged.update(remote_val)
            out[key] = merged
        else:
            out[key] = remote_val
    return out


def _merge_personal_docs(local: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any]:
    """Union personal statuses / prefs / first-seen; remote wins overlapping keys."""
    out = dict(local)
    for key in ("personal", "libraryFirstSeen"):
        local_map = local.get(key) if isinstance(local.get(key), dict) else {}
        remote_map = remote.get(key) if isinstance(remote.get(key), dict) else {}
        out[key] = _merge_map_remote_wins(local_map, remote_map)
    local_prefs = local.get("prefs") if isinstance(local.get("prefs"), dict) else {}
    remote_prefs = remote.get("prefs") if isinstance(remote.get("prefs"), dict) else {}
    merged_prefs = dict(local_prefs)
    for key, remote_val in remote_prefs.items():
        local_val = merged_prefs.get(key)
        if isinstance(local_val, dict) and isinstance(remote_val, dict):
            merged_prefs[key] = _merge_map_remote_wins(local_val, remote_val)
        else:
            merged_prefs[key] = remote_val
    out["prefs"] = merged_prefs

    local_manual = local.get("manual") if isinstance(local.get("manual"), list) else []
    remote_manual = remote.get("manual") if isinstance(remote.get("manual"), list) else []
    manual_by_key: dict[str, Any] = {}
    manual_order: list[str] = []

    def _manual_key(row: Any) -> str:
        if isinstance(row, dict):
            mid = row.get("id")
            if mid is not None and str(mid).strip():
                return f"id:{str(mid).strip()}"
            title = row.get("title") or row.get("name")
            if title is not None and str(title).strip():
                return f"title:{str(title).strip().lower()}"
            return f"row:{_stable_row_fingerprint(row)}"
        return f"row:{_stable_row_fingerprint(row)}"

    for row in local_manual:
        key = _manual_key(row)
        if key not in manual_by_key:
            manual_order.append(key)
        manual_by_key[key] = row
    for row in remote_manual:
        key = _manual_key(row)
        if key not in manual_by_key:
            manual_order.append(key)
        if isinstance(manual_by_key.get(key), dict) and isinstance(row, dict):
            merged = dict(manual_by_key[key])
            merged.update(row)
            manual_by_key[key] = merged
        else:
            manual_by_key[key] = row
    out["manual"] = [manual_by_key[k] for k in manual_order]

    for key, value in remote.items():
        if key in {"personal", "prefs", "manual", "libraryFirstSeen", "updated_at"}:
            continue
        out[key] = value
    return out


_STEAM_MATCH_FIELDS = (
    "steam_appid",
    "steam_review_percent",
    "steam_review_count",
    "steam_review_desc",
    "steam_reviews_fetched_at",
    "steam_reviews_checked_at",
    "steam_tags_appid",
    "steam_filled_fields",
    "steam_applied_override",
    "coop_online",
    "coop_local",
    "metacritic_score",
    "protondb_tier",
    "protondb_confidence",
    "protondb_report_count",
    "protondb_score",
    "protondb_trending_tier",
    "protondb_appid",
)


def _mirror_appid(value: Any) -> str | None:
    if value in (None, "", 0, "0"):
        return None
    return str(value)


def _merge_catalog_row(local: dict[str, Any], remote: dict[str, Any], *, filename: str) -> dict[str, Any]:
    """Remote wins; when its Steam match changed or was cleared, drop the old match's data."""
    merged = dict(local)
    native_steam = filename in ("games_steam.json", "games_wishlist.json")
    if not native_steam:
        local_app = _mirror_appid(local.get("steam_appid")) or _mirror_appid(local.get("steam_tags_appid"))
        remote_app = _mirror_appid(remote.get("steam_appid")) or _mirror_appid(remote.get("steam_tags_appid"))
        remote_has_match = "steam_appid" in remote or "steam_tags_appid" in remote
        local_tags = _mirror_appid(local.get("steam_tags_appid"))
        remote_tags = _mirror_appid(remote.get("steam_tags_appid"))
        changed = bool(
            remote_has_match
            and (
                (local_app is not None and local_app != remote_app)
                or (local_tags is not None and remote_tags is not None and local_tags != remote_tags)
            )
        )
        if changed:
            fields = set(_STEAM_MATCH_FIELDS)
            filled = local.get("steam_filled_fields")
            if isinstance(filled, list):
                fields.update(k for k in filled if isinstance(k, str))
            if local.get("image_source") in ("steam_search", "steam_search_upgrade"):
                fields.update(("header_image", "library_image", "image_source"))
            for key in fields:
                merged.pop(key, None)
        elif (
            remote_tags is not None
            and remote_tags == local_tags
            and isinstance(local.get("steam_filled_fields"), list)
        ):
            # Same match: only explicitly cleared fields are removed. An omitted
            # field may simply never have been populated on the remote copy.
            cleared = remote.get("steam_cleared_fields")
            cleared_fields = {k for k in cleared if isinstance(k, str)} if isinstance(cleared, list) else set()
            for key in local["steam_filled_fields"]:
                if isinstance(key, str) and key not in remote and key in cleared_fields:
                    merged.pop(key, None)
        if remote_has_match and "steam_applied_override" in local and "steam_applied_override" not in remote:
            # Remote catalog records the match without an applied override.
            if changed or remote_app is not None:
                merged.pop("steam_applied_override", None)
    if "price" in remote and "price_unverified_since" not in remote:
        merged.pop("price_unverified_since", None)
    merged.update(remote)
    if (
        not native_steam
        and not changed
        and remote_tags is not None
        and remote_tags == local_tags
        and isinstance(local.get("steam_filled_fields"), list)
    ):
        retained = [
            key
            for key in local["steam_filled_fields"]
            if isinstance(key, str) and key not in remote and key in merged
        ]
        if retained:
            remote_filled = remote.get("steam_filled_fields")
            current = list(remote_filled) if isinstance(remote_filled, list) else []
            merged["steam_filled_fields"] = sorted(
                set(k for k in current if isinstance(k, str)) | set(retained)
            )
    return merged


def _merge_catalog_docs(local: Any, remote: Any, *, filename: str) -> dict[str, Any]:
    if not isinstance(remote, dict):
        raise ValueError(f"{filename}: remote must be a JSON object")
    local_doc = local if isinstance(local, dict) else {}
    if filename == "itad_prices.json":
        out = dict(local_doc)
        out.update({k: v for k, v in remote.items() if k != "by_key"})
        local_bk = local_doc.get("by_key") if isinstance(local_doc.get("by_key"), dict) else {}
        remote_bk = remote.get("by_key") if isinstance(remote.get("by_key"), dict) else {}
        out["by_key"] = _merge_map_remote_wins(local_bk, remote_bk)
        return out

    out = dict(local_doc)
    out.update({k: v for k, v in remote.items() if k != "games"})
    local_games = local_doc.get("games") if isinstance(local_doc.get("games"), list) else []
    remote_games = remote.get("games") if isinstance(remote.get("games"), list) else []
    by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    def _ingest(rows: list[Any], *, remote_side: bool) -> None:
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = _catalog_row_key(row)
            if key is None:
                title = str(row.get("title") or row.get("name") or "").strip().lower()
                store = str(row.get("store") or "steam").strip() or "steam"
                if title:
                    key = f"unkeyed:{store}:{title}"
                else:
                    key = f"unkeyed:{_stable_row_fingerprint(row)}"
            if key not in by_key:
                order.append(key)
                by_key[key] = dict(row)
                continue
            if remote_side:
                by_key[key] = _merge_catalog_row(by_key[key], row, filename=filename)

    _ingest(local_games, remote_side=False)
    _ingest(remote_games, remote_side=True)
    out["games"] = [by_key[k] for k in order]
    if "game_count" in out or "game_count" in remote or "game_count" in local_doc:
        out["game_count"] = len(out["games"])
    return out


def _load_local_json_object(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return doc if isinstance(doc, dict) else None


def import_remote_mirror_to_profile(
    *,
    authorization: str,
    profile_id: str | None = None,
    source_profile_id: str | None = None,
    paths: list[str] | None = None,
    include_personal: bool = True,
    allow_empty_catalogs: bool = False,
    mode: str = "overwrite",
) -> dict[str, Any]:
    """Import mirrored artifacts into the **active** profile only.

    Naming a different destination ``profile_id`` raises :class:`MirrorProfileMismatch`
    (HTTP 409). ``source_profile_id`` selects which cloud folder to pull from.
    ``mode`` is ``overwrite`` (replace matching files) or ``merge`` (union catalogs /
    personal maps; remote wins overlapping keys).
    """
    from shared.server_catalog_import import import_catalog_payload, is_allowed_catalog_filename
    from shared.server_personal import save_personal_doc
    from shared.supabase_auth import verify_bearer_user

    import_mode = str(mode or "overwrite").strip().lower()
    if import_mode not in {"overwrite", "merge"}:
        raise ValueError('mode must be "overwrite" or "merge"')

    active = get_active_profile_id()
    if profile_id is not None and str(profile_id) != active:
        raise MirrorProfileMismatch(
            f"profile mismatch (active={active!r}, claimed={str(profile_id)!r})"
        )
    pid = active
    user = verify_bearer_user(authorization)
    if not user:
        raise PermissionError("invalid session")
    user_id = str(user.get("id") or "")

    source_pid = (source_profile_id or "").strip() or None
    if source_pid is not None:
        from shared.profile_paths import normalize_profile_id

        source_pid = normalize_profile_id(source_pid)
    else:
        profiles = list_remote_mirror_profile_ids(authorization=authorization)
        source_pid = prefer_mirror_source_profile(
            profiles, active_profile_id=active, user_id=user_id
        )
        if source_pid is None:
            source_pid = active

    remote_rows = list_remote_mirror_artifacts(authorization=authorization, profile_id=source_pid)
    remote_paths = {str(row.get("path") or "").strip() for row in remote_rows}
    remote_paths.discard("")
    candidates: list[str] = []
    for path in sorted(remote_paths):
        if not is_allowed_relative(path):
            continue
        if path == "data/personal.json" and not include_personal:
            continue
        candidates.append(path)
    if paths is not None:
        wanted = {str(item).strip().lstrip("/") for item in paths if str(item).strip()}
        candidates = [rel for rel in candidates if rel in wanted]
    if not candidates:
        raise ValueError("no importable mirror artifacts")
    staged: dict[str, Any] = {}
    for rel in candidates:
        body = download_remote_mirror_artifact(
            authorization=authorization, artifact_path=rel, profile_id=source_pid
        )
        doc = _parse_mirror_json(body, rel)
        _validate_mirror_staged_doc(rel, doc, allow_empty_catalogs=allow_empty_catalogs)
        if import_mode == "merge":
            local_path = _mirror_artifact_write_path(rel, profile_id=pid)
            local_doc = _load_local_json_object(local_path)
            if local_doc is not None:
                if rel == "data/personal.json":
                    doc = _merge_personal_docs(local_doc, doc)
                else:
                    doc = _merge_catalog_docs(local_doc, doc, filename=rel)
                # Refuse empty catalogs produced by merge when empty is not allowed.
                _validate_mirror_staged_doc(rel, doc, allow_empty_catalogs=allow_empty_catalogs)
        staged[rel] = doc
    write_paths = [_mirror_artifact_write_path(rel, profile_id=pid) for rel in staged]
    backups: dict[Path, bytes | None] = {}
    for path in write_paths:
        try:
            backups[path] = path.read_bytes() if path.is_file() else None
        except OSError:
            backups[path] = None
    imported: list[str] = []
    personal_saved = False
    from shared.profile_paths import reset_request_profile_id, set_request_profile_id

    # Pin active profile for the write phase so a concurrent profile switch cannot
    # divert save_personal_doc() (no profile_id arg) into another profile root.
    # Reset the ContextVar token so any outer request pin is restored.
    pin_token = set_request_profile_id(pid)
    try:
        catalogs: dict[str, Any] = {}
        for rel, doc in staged.items():
            if rel == "data/personal.json":
                save_personal_doc(doc, allow_empty=False)
                imported.append(rel)
                personal_saved = True
                continue
            if is_allowed_catalog_filename(rel):
                catalogs[rel] = doc
        if catalogs:
            batch = import_catalog_payload({"catalogs": catalogs, "profile": pid})
            imported.extend(batch.get("imported") or [])
    except Exception:
        from shared.safe_write import atomic_write_bytes

        restore_failed: list[str] = []
        for path, prior in backups.items():
            try:
                if prior is None:
                    if path.is_file():
                        path.unlink()
                else:
                    atomic_write_bytes(path, prior)
            except OSError:
                restore_failed.append(str(path))
        if restore_failed:
            print(
                f"[cloud_mirror] import rollback could not restore: {', '.join(restore_failed)}",
                file=sys.stderr,
                flush=True,
            )
        raise
    finally:
        reset_request_profile_id(pin_token)
    seen: set[str] = set()
    ordered: list[str] = []
    for name in imported:
        if name in seen:
            continue
        seen.add(name)
        ordered.append(name)
    return {
        "ok": True,
        "imported": ordered,
        "count": len(ordered),
        "personal": personal_saved,
        "sourceProfile": source_pid,
        "profile": pid,
        "mode": import_mode,
    }
