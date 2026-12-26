"""Personal doc load/save (personal.json) — extracted from server.py."""

from __future__ import annotations

import json
import sys
import threading
import time
from typing import Any

from shared.personal_lock import personal_file_lock
from shared.profile_paths import personal_backup_dir, personal_dir, personal_path
from shared.safe_write import atomic_write_text

PERSONAL_BACKUP_KEEP = 10
PERSONAL_MAX_BYTES = 32 * 1024 * 1024  # 32 MB hard cap on the PUT body

_personal_lock = threading.RLock()
_personal_last_backup_at = 0.0

BAKLOG_ALLOW_EMPTY_HEADER = "X-BAKLOG-Allow-Empty"


class PersonalCorruptError(RuntimeError):
    """personal.json is unreadable and no backup could be restored."""


class PersonalEmptyOverwriteError(RuntimeError):
    """Refusing to replace a populated personal doc with a fully empty payload."""


def _empty_personal_doc() -> dict[str, Any]:
    return {
        "personal": {},
        "prefs": {},
        "manual": [],
        "libraryFirstSeen": {},
        "updated_at": None,
        "schema_version": 1,
    }


def _personal_doc_is_meaningful(doc: dict[str, Any]) -> bool:
    """True when the stored doc carries personal edits, manual games, or first-seen stamps."""
    personal = doc.get("personal")
    if isinstance(personal, dict):
        if any(k != "__migrated_v3" for k in personal):
            return True
    manual = doc.get("manual")
    if isinstance(manual, list) and manual:
        return True
    library_first_seen = doc.get("libraryFirstSeen")
    if isinstance(library_first_seen, dict) and library_first_seen:
        return True
    return False


def _personal_payload_is_empty(validated: dict[str, Any]) -> bool:
    """True when the incoming payload has no personal/manual/first-seen data."""
    personal = validated.get("personal") or {}
    if not isinstance(personal, dict):
        return True
    if any(k != "__migrated_v3" for k in personal):
        return False
    manual = validated.get("manual") or []
    if isinstance(manual, list) and manual:
        return False
    library_first_seen = validated.get("libraryFirstSeen") or {}
    if isinstance(library_first_seen, dict) and library_first_seen:
        return False
    return True


def _normalize_personal_doc(doc: dict[str, Any]) -> dict[str, Any]:
    doc.setdefault("personal", {})
    doc.setdefault("prefs", {})
    doc.setdefault("manual", [])
    doc.setdefault("libraryFirstSeen", {})
    doc.setdefault("updated_at", None)
    doc.setdefault("schema_version", 1)
    return doc


def _restore_personal_from_backup() -> dict[str, Any] | None:
    backup_dir = personal_backup_dir()
    if not backup_dir.is_dir():
        return None
    backups = sorted(backup_dir.glob("personal-*.json"), reverse=True)
    for backup in backups:
        try:
            with backup.open("r", encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(doc, dict):
            return _normalize_personal_doc(doc)
    return None


def load_personal_doc() -> dict[str, Any]:
    with _personal_lock, personal_file_lock(personal_path(), create=False):
        path = personal_path()
        if not path.exists():
            return _empty_personal_doc()
        try:
            with path.open("r", encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            restored = _restore_personal_from_backup()
            if restored is not None:
                print(
                    f"[personal] primary file corrupt ({exc!r}); serving newest backup",
                    file=sys.stderr,
                    flush=True,
                )
                return restored
            raise PersonalCorruptError(
                f"personal data at {path} is corrupt and no backup could be read"
            ) from exc
        if not isinstance(doc, dict):
            raise PersonalCorruptError(f"personal data at {path} is not a JSON object")
        return _normalize_personal_doc(doc)


def _validate_personal_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    personal = payload.get("personal", {})
    prefs = payload.get("prefs", {})
    manual = payload.get("manual", [])
    library_first_seen = payload.get("libraryFirstSeen", {})
    if not isinstance(personal, dict):
        raise ValueError("personal must be an object")
    if not isinstance(prefs, dict):
        raise ValueError("prefs must be an object")
    if not isinstance(manual, list):
        raise ValueError("manual must be an array")
    if not isinstance(library_first_seen, dict):
        raise ValueError("libraryFirstSeen must be an object")
    return {
        "personal": personal,
        "prefs": prefs,
        "manual": manual,
        "libraryFirstSeen": library_first_seen,
    }


def _rotate_personal_backup() -> None:
    """Keep a rolling set of timestamped backups so a bad save can't wipe edits."""
    global _personal_last_backup_at
    now = time.time()
    if now - _personal_last_backup_at < 300:
        return
    path = personal_path()
    if not path.exists():
        return
    backup_dir = personal_backup_dir()
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    backup = backup_dir / f"personal-{stamp}.json"
    try:
        backup.write_bytes(path.read_bytes())
    except OSError as exc:
        print(f"[personal] backup failed: {exc!r}", file=sys.stderr)
        return
    _personal_last_backup_at = now
    backups = sorted(backup_dir.glob("personal-*.json"))
    for old in backups[:-PERSONAL_BACKUP_KEEP]:
        try:
            old.unlink()
        except OSError:
            pass


def _rebind_after_save() -> None:
    """Refresh server module paths after personal.json write (profile switch tests)."""
    import server as mod

    mod._refresh_personal_paths()


DROPPED_IDS_KEY = "__dropped_ids_v1"


def _dropped_sets(raw: Any) -> dict[str, list[str]]:
    if not isinstance(raw, dict):
        return {}
    return {
        str(store): [str(i) for i in ids if i not in (None, "")]
        for store, ids in raw.items()
        if isinstance(ids, list)
    }


def merge_dropped_ids(base: Any, incoming: Any, current: Any) -> dict[str, list[str]]:
    """Three-way merge of removal records: apply the client's changes to disk state."""
    b, inc, cur = (_dropped_sets(x) for x in (base, incoming, current))
    out: dict[str, list[str]] = {}
    for store in dict.fromkeys([*cur, *inc, *b]):
        bs, ins, cs = set(b.get(store, [])), set(inc.get(store, [])), set(cur.get(store, []))
        kept: list[str] = []
        for i in dict.fromkeys([*cur.get(store, []), *inc.get(store, [])]):
            if (i in ins) != (i in bs):
                keep = i in ins
            else:
                keep = i in cs
            if keep:
                kept.append(i)
        if kept:
            out[store] = kept
    return out


def save_personal_doc(payload: dict[str, Any], *, allow_empty: bool = False) -> dict[str, Any]:
    """Atomic write: fsync'd temp file + os.replace(). Never partial; never corrupted."""
    with _personal_lock, personal_file_lock(personal_path()):
        validated = _validate_personal_payload(payload)
        base = payload.get("base_dropped_ids")
        if isinstance(base, dict):
            current = load_personal_doc().get("personal") or {}
            incoming = validated["personal"]
            if DROPPED_IDS_KEY in incoming or DROPPED_IDS_KEY in current or base:
                merged = merge_dropped_ids(
                    base, incoming.get(DROPPED_IDS_KEY), current.get(DROPPED_IDS_KEY)
                )
                if merged != _dropped_sets(incoming.get(DROPPED_IDS_KEY)):
                    validated["personal"] = {**incoming, DROPPED_IDS_KEY: merged}
        if not allow_empty and _personal_payload_is_empty(validated):
            existing = load_personal_doc()
            if _personal_doc_is_meaningful(existing):
                path = personal_path()
                print(
                    f"[personal] refusing empty overwrite of populated doc at {path}",
                    file=sys.stderr,
                    flush=True,
                )
                raise PersonalEmptyOverwriteError("refusing empty overwrite")
        doc = _empty_personal_doc()
        doc.update(validated)
        doc["updated_at"] = time.time()
        pdir = personal_dir()
        pdir.mkdir(parents=True, exist_ok=True)
        path = personal_path()
        _rotate_personal_backup()
        atomic_write_text(path, json.dumps(doc, ensure_ascii=False, indent=2))
        _rebind_after_save()
        return doc
