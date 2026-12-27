"""Durable journal for admin claims runs, shared across profiles."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from shared.safe_write import atomic_write_text

CLAIMS_JOBS = frozenset({"claimSources", "buildClaims"})
LOCK = threading.RLock()
STATE_FILE: Path | None = None


class ClaimsRunStateError(ValueError):
    pass


def is_claims_run(run: Any) -> bool:
    return bool(getattr(run, "_internal", False) and getattr(run, "key", None) in CLAIMS_JOBS)


def path_for(manager: Any) -> Path:
    if STATE_FILE is not None:
        return Path(STATE_FILE)
    explicit = getattr(manager, "_claims_state_dir", None)
    if explicit is not None:
        return Path(explicit) / "claims_run_state.json"
    from shared import profile_paths

    return Path(profile_paths.PROFILES_DIR) / "claims_run_state.json"


def read(manager: Any) -> dict[str, Any]:
    path = path_for(manager)
    with LOCK:
        if not path.exists():
            return {"active": {}, "interrupted": {}, "pending_history": []}
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ClaimsRunStateError(
                f"cannot read claims run state: {exc}; rebuild the free-claims feed"
            ) from exc
        if (
            not isinstance(doc, dict)
            or not isinstance(doc.get("active"), dict)
            or not isinstance(doc.get("interrupted"), dict)
            or not isinstance(doc.get("pending_history", []), list)
        ):
            raise ClaimsRunStateError(
                "claims run state is invalid; rebuild the free-claims feed"
            )
        doc.setdefault("pending_history", [])
        return doc


def _write(manager: Any, doc: dict[str, Any]) -> None:
    atomic_write_text(path_for(manager), json.dumps(doc, ensure_ascii=False, indent=2))


def _entry(run: Any) -> dict[str, Any]:
    return {
        "id": run.id,
        "key": run.key,
        "label": run.label,
        "profile_id": run.profile_id,
        "started_at": run.started_at or time.time(),
        "dry_run": "--dry-run" in (run._internal_extra_args or []),
        "lane": "internal",
    }


def _interrupted(entry: dict[str, Any], note: str, status: str = "cancelled") -> dict[str, Any]:
    out = dict(entry)
    out.update(
        {
            "status": status,
            "ended_at": time.time(),
            "exit_code": -1,
            "line_count": 0,
            "note": note,
            "interrupted": True,
        }
    )
    return out


def start(manager: Any, run: Any) -> None:
    if not is_claims_run(run):
        return
    with LOCK:
        try:
            doc = read(manager)
        except ClaimsRunStateError:
            # Allow a rebuild to repair an unreadable journal, keeping publishing blocked.
            doc = {
                "active": {},
                "interrupted": {
                    "buildClaims": {
                        "id": "unknown",
                        "key": "buildClaims",
                        "label": "Build free claims feed",
                        "status": "failed",
                        "interrupted": True,
                        "note": "claims run state was unreadable",
                    }
                },
                "pending_history": [],
            }
        doc["active"][run.id] = _entry(run)
        _write(manager, doc)


def finish(manager: Any, run: Any, *, shutdown: bool = False) -> None:
    if not is_claims_run(run):
        return
    with LOCK:
        doc = read(manager)
        entry = doc["active"].pop(run.id, None)
        if entry is None:
            return
        if run.started_at:
            entry["started_at"] = run.started_at
        success = run.status == "done" and run.exit_code == 0
        interrupted = not success and (
            run.status == "cancelled"
            or run.cancelled
            or (shutdown and run.status != "failed")
        )
        if success and not entry.get("dry_run"):
            doc["interrupted"].pop(run.key, None)
        elif not success and not interrupted and run.key == "buildClaims" and not entry.get("dry_run"):
            doc["interrupted"][run.key] = _interrupted(
                entry,
                "free-claims build failed - rebuild the feed before publishing",
                status="failed",
            )
        elif interrupted and not entry.get("dry_run"):
            note = (
                "interrupted - server stopped while this claims job was running"
                if shutdown
                else "interrupted - claims job was cancelled"
            )
            doc["interrupted"][run.key] = _interrupted(entry, note)
        if shutdown:
            summary = run.to_summary()
            if interrupted:
                # Keep the live status unchanged until shutdown() cancels the process.
                note = "interrupted - server stopped while this claims job was running"
                run._history_note = note
                summary.update(
                    {
                        "status": "cancelled",
                        "exit_code": -1,
                        "ended_at": run.ended_at or time.time(),
                        "note": note,
                        "interrupted": True,
                    }
                )
            doc["pending_history"].append(summary)
        _write(manager, doc)


def recover(manager: Any) -> None:
    """Convert runs left active by a previous server process into interruptions."""
    with LOCK:
        doc = read(manager)
        if not doc["active"]:
            return
        for entry in doc["active"].values():
            summary = _interrupted(
                entry,
                "interrupted - previous server stopped while this claims job was running",
                status="failed",
            )
            if not entry.get("dry_run"):
                doc["interrupted"][entry["key"]] = summary
            doc["pending_history"].append(summary)
        doc["active"] = {}
        _write(manager, doc)


def history_recorded(manager: Any, run_id: str) -> None:
    with LOCK:
        doc = read(manager)
        remaining = [h for h in doc["pending_history"] if h.get("id") != run_id]
        if len(remaining) != len(doc["pending_history"]):
            doc["pending_history"] = remaining
            _write(manager, doc)
