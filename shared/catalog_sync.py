"""Three-way merging for catalogs written by parallel store-sync and enrichment runs."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_MISSING = object()
_states: dict[str, _State] = {}
_thread_lock = threading.RLock()
_role: str | None = None
_IS_WINDOWS = sys.platform == "win32"

_REVIEW_GROUP = (
    "steam_review_percent",
    "steam_review_count",
    "steam_review_desc",
    "steam_reviews_fetched_at",
    "steam_reviews_checked_at",
)

_ENRICHMENT = frozenset(
    {
        *_REVIEW_GROUP,
        "hltb_main_hours",
        "hltb_main_extra_hours",
        "hltb_completionist_hours",
        "hltb_match_confidence",
        "hltb_name",
        "hltb_id",
        "coop_online",
        "coop_local",
        "metacritic_score",
        "steam_appid",
        "steam_tags_appid",
        "steam_filled_fields",
        "steam_applied_override",
        "protondb_appid",
        "protondb_tier",
        "protondb_best",
        "protondb_trending",
        "protondb_total",
        "steam_cover_reset",
        "image_source",
    }
)

_STORE_FIELDS = frozenset(
    {
        "playtime_minutes",
        "last_played",
        "last_seen",
        "stale",
        "stale_since",
        "price",
        "price_initial",
        "discount_percent",
        "price_unverified_since",
        "currency",
        "price_amount",
        "price_initial_amount",
        "currency_native",
        "wishlist_priority",
        "wishlist_added",
    }
)


def _same(a: Any, b: Any) -> bool:
    if a is _MISSING or a is None:
        return b is _MISSING or b is None
    if b is _MISSING or b is None:
        return False
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def _put(doc: dict, key: str, value: Any) -> None:
    if value is _MISSING:
        doc.pop(key, None)
    else:
        doc[key] = value


def _is_catalog(path: Path) -> bool:
    return path.name.startswith("games_") and path.name.endswith(".json")


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _parse(text: str | bytes | None) -> dict | None:
    if text is None:
        return None
    try:
        data = json.loads(text)
    except (ValueError, UnicodeDecodeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("games"), list):
        return data
    return None


def _index(rows: list) -> dict[tuple, Any]:
    out: dict[tuple, Any] = {}
    counts: dict[tuple, int] = {}
    for row in rows:
        if isinstance(row, dict):
            if row.get("id") is not None:
                ident: tuple = ("id", str(row["id"]))
            elif row.get("appid") is not None:
                ident = ("appid", str(row["appid"]))
            else:
                ident = ("row", json.dumps(row, sort_keys=True, ensure_ascii=False))
        else:
            ident = ("row", json.dumps(row, sort_keys=True, ensure_ascii=False))
        n = counts.get(ident, 0)
        counts[ident] = n + 1
        out[(*ident, n)] = row
    return out


@dataclass
class _State:
    base: dict | None
    expected: dict | None
    written: bool = False
    previous_output: dict | None = None
    changed: bool = False
    removed: set = field(default_factory=set)
    added: dict = field(default_factory=dict)
    fields: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    external_rows: dict = field(default_factory=dict)


def reset(label: str | None = None) -> None:
    """Start tracking a new fetcher or enricher run."""
    global _role
    with _thread_lock:
        _states.clear()
        if label and label.startswith("enrich"):
            _role = "enrich"
        elif label and label.startswith("fetch"):
            _role = "fetch"
        else:
            _role = None


def remember(path: Path, text: str | bytes | None) -> None:
    if not _is_catalog(path):
        return
    key = _key(path)
    with _thread_lock:
        state = _states.get(key)
        if state is not None and not state.written:
            # Keep the first snapshot: later reads in the same run may only
            # inspect metadata or carry enrichment into rows built earlier.
            if state.base is not None or text is None:
                return
        doc = _parse(text)
        if text is not None and doc is None:
            _states.pop(key, None)
            return
        _states[key] = _State(base=doc, expected=doc)


class TrackedCatalogPath(type(Path())):  # type: ignore[misc]
    __slots__ = ()

    def read_text(self, *args, **kwargs):
        text = super().read_text(*args, **kwargs)
        remember(self, text)
        return text

    def read_bytes(self):
        data = super().read_bytes()
        remember(self, data)
        return data

    def exists(self, *args, **kwargs):
        result = super().exists(*args, **kwargs)
        if not result and _is_catalog(self):
            key = _key(self)
            with _thread_lock:
                state = _states.get(key)
                if state is None or state.written:
                    _states[key] = _State(base=None, expected=None)
        return result


def tracked(path: Path) -> Path:
    if _is_catalog(path):
        return TrackedCatalogPath(path)
    return path


@contextmanager
def catalog_lock(path: Path, timeout: float = 30.0) -> Iterator[None]:
    """Serialize catalog writes across threads and processes."""
    with _thread_lock:
        lock_dir = path.parent / "cache" / "catalog_locks"
        lock_dir.mkdir(parents=True, exist_ok=True)
        handle = open(lock_dir / (path.name + ".lock"), "a+b")  # noqa: SIM115
        acquired = False
        try:
            deadline = time.monotonic() + timeout
            while not acquired:
                try:
                    if _IS_WINDOWS:
                        import msvcrt

                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting to write {path.name}") from None
                    time.sleep(0.05)
            yield
        finally:
            try:
                if acquired:
                    if _IS_WINDOWS:
                        import msvcrt

                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()


def _record_external(state: _State, old: dict | None, new: dict) -> None:
    old = old or {"games": []}
    old_rows = _index(old.get("games") or [])
    new_rows = _index(new.get("games") or [])
    state.changed = True

    for key in old_rows.keys() - new_rows.keys():
        state.removed.add(key)
        state.added.pop(key, None)
        state.fields.pop(key, None)
        state.external_rows.pop(key, None)

    for key, row in new_rows.items():
        if key not in old_rows:
            state.removed.discard(key)
            state.added[key] = row
            state.fields.pop(key, None)
            state.external_rows[key] = row
            continue
        before = old_rows[key]
        if not isinstance(before, dict) or not isinstance(row, dict):
            continue
        if key in state.added:
            state.added[key] = row
        changes = state.fields.setdefault(key, {})
        state.external_rows[key] = row
        for name in before.keys() | row.keys():
            a = before.get(name, _MISSING)
            b = row.get(name, _MISSING)
            if not _same(a, b):
                changes[name] = b

    for name in (old.keys() | new.keys()) - {"games", "game_count"}:
        a = old.get(name, _MISSING)
        b = new.get(name, _MISSING)
        if not _same(a, b):
            state.meta[name] = b


def _writer_role() -> str | None:
    if _role:
        return _role
    frame = sys._getframe(1)
    while frame is not None:
        filename = str(frame.f_globals.get("__file__") or "").replace("\\", "/")
        name = filename.rsplit("/", 1)[-1]
        if name.startswith("enrich_"):
            return "enrich"
        if name.startswith("fetch_"):
            return "fetch"
        frame = frame.f_back
    return None


def _enrichment_field(name: str) -> bool:
    return name in _ENRICHMENT or name.startswith(("protondb_", "nintendo_")) and name != "nintendo_product_id"


def _prefer_external(name: str, local: Any, external: Any, role: str | None) -> bool:
    if role == "fetch":
        if _enrichment_field(name):
            return True
        if (local is _MISSING or local is None or local == [] or local == "") and external not in (
            _MISSING,
            None,
        ):
            return True
        return False
    if role == "enrich":
        return name in _STORE_FIELDS
    return local is _MISSING or local is None


_MATCH_DATA = frozenset(
    {
        *_REVIEW_GROUP,
        "steam_appid",
        "steam_tags_appid",
        "steam_filled_fields",
        "steam_applied_override",
        "steam_legacy_store_fields",
        "steam_cleared_fields",
        "coop_online",
        "coop_local",
        "metacritic_score",
        "steam_cover_reset",
    }
)
_MATCH_FILL_FIELDS = (
    "genres",
    "release_date",
    "developers",
    "publishers",
    "controller_support",
    "early_access",
)


def _app(value: Any) -> str | None:
    if value is _MISSING or value in (None, "", 0, "0"):
        return None
    return str(value)


def _match(row: dict) -> str | None:
    return _app(row.get("steam_appid")) or _app(row.get("steam_tags_appid"))


def _match_changed(row: dict, base: dict) -> bool:
    return _match(row) != _match(base) or not _same(
        row.get("steam_applied_override"), base.get("steam_applied_override")
    )


def _filled(row: dict) -> set:
    value = row.get("steam_filled_fields")
    return {k for k in value if isinstance(k, str)} if isinstance(value, list) else set()


def _reconcile_steam_match(
    merged: dict,
    base: dict,
    local: dict,
    external: dict,
    previous: dict | None,
) -> None:
    """Keep match-dependent enrichment attached to the Steam match that produced it."""
    store = local.get("store") or base.get("store") or external.get("store")
    if store == "steam" or (store == "wishlist" and not (
        local.get("wishlist_store") or base.get("wishlist_store") or external.get("wishlist_store")
    )):
        return

    local_changed = _match_changed(local, base)
    external_changed = _match_changed(external, base)
    if not local_changed and not external_changed:
        return

    if external_changed and not local_changed:
        winner, loser = external, local
    elif local_changed and not external_changed:
        winner, loser = local, external
    elif previous is not None and _match_changed(local, previous):
        winner, loser = local, external
    elif _match(merged) == _match(external):
        winner, loser = external, local
    else:
        winner, loser = local, external

    target = _match(winner)
    if _match(loser) == target:
        # Both writers agree on the app. Still reject ProtonDB data recorded
        # for a different app.
        proton = _app(merged.get("protondb_appid"))
        if proton is not None and target is not None and proton != target:
            for name in set(merged) | set(winner):
                if name.startswith("protondb_"):
                    _put(merged, name, winner.get(name, _MISSING))
        return

    loser_proton = _app(loser.get("protondb_appid"))
    proton_compatible = (
        target is not None
        and loser_proton == target
        and _app(winner.get("protondb_appid")) in (None, target)
        and not any(winner.get(k) is not None for k in ("protondb_tier",))
    )

    names = set(_MATCH_DATA)
    names.update(k for source in (merged, base, local, external) for k in source if k.startswith("protondb_"))
    for name in names:
        if name.startswith("protondb_") and proton_compatible:
            _put(merged, name, loser.get(name, _MISSING))
        else:
            _put(merged, name, winner.get(name, _MISSING))

    winner_filled = _filled(winner)
    loser_filled = _filled(loser)
    base_filled = _filled(base)
    for name in _MATCH_FILL_FIELDS:
        loser_value = loser.get(name, _MISSING)
        base_value = base.get(name, _MISSING)
        winner_value = winner.get(name, _MISSING)
        loser_steam = name in loser_filled or (
            name in base_filled and _same(loser_value, base_value)
        )
        if loser_steam:
            _put(merged, name, winner_value)
        elif not _same(loser_value, base_value) and loser_value not in (_MISSING, None, "", []):
            # The losing writer supplied independent store metadata.
            _put(merged, name, loser_value)
            if name in winner_filled:
                remaining = sorted(_filled(merged) - {name})
                if remaining:
                    merged["steam_filled_fields"] = remaining
                else:
                    merged.pop("steam_filled_fields", None)
        else:
            _put(merged, name, winner_value)

    image_fields = ("header_image", "library_image", "image_source")
    steam_images = ("steam_search", "steam_search_upgrade")
    if any(source.get("image_source") in steam_images for source in (base, local, external, merged)):
        loser_image_changed = any(
            not _same(loser.get(n, _MISSING), base.get(n, _MISSING)) for n in image_fields
        )
        loser_store_image = (
            loser_image_changed
            and loser.get("image_source") not in steam_images
            and (loser.get("header_image") or loser.get("library_image"))
        )
        if not loser_store_image:
            for name in image_fields:
                _put(merged, name, winner.get(name, _MISSING))


def _merge(state: _State, output: dict) -> dict:
    base = state.base or {"games": []}
    base_rows = _index(base.get("games") or [])
    out_rows = _index(output.get("games") or [])
    previous = _index(state.previous_output.get("games") or []) if state.previous_output else None
    role = _writer_role()

    result_rows = []
    for key, row in out_rows.items():
        if key in state.removed:
            continue
        changes = state.fields.get(key) or {}
        if not isinstance(row, dict):
            result_rows.append(row)
            continue
        merged = dict(row)
        base_row = base_rows.get(key)
        if not isinstance(base_row, dict):
            base_row = {}
        prev_row = previous.get(key) if previous is not None else None

        # A row added by the other writer and also added locally: combine them.
        if key in state.added and key not in base_rows and isinstance(state.added[key], dict):
            for name, value in state.added[key].items():
                if name not in merged or merged[name] is None:
                    merged[name] = value

        # Keep review percentage and count from the same source.
        review_changes = [n for n in _REVIEW_GROUP if n in changes]
        if review_changes:
            local_review_changed = any(
                not _same(row.get(n, _MISSING), base_row.get(n, _MISSING))
                for n in ("steam_review_percent", "steam_review_count")
            )
            later_local = isinstance(prev_row, dict) and any(
                not _same(row.get(n, _MISSING), prev_row.get(n, _MISSING))
                for n in ("steam_review_percent", "steam_review_count")
            )
            take_external = not later_local and (
                not local_review_changed
                or _prefer_external(
                    "steam_review_percent",
                    row.get("steam_review_percent", _MISSING),
                    changes.get("steam_review_percent", _MISSING),
                    role,
                )
            )
            if take_external:
                external_row = state.external_rows.get(key)
                summary_changed = any(
                    n in changes for n in _REVIEW_GROUP if n != "steam_reviews_checked_at"
                )
                if isinstance(external_row, dict) and summary_changed:
                    # Copy one complete summary, including values that did not
                    # differ from the baseline for the external writer.
                    for n in _REVIEW_GROUP:
                        _put(merged, n, external_row.get(n, _MISSING))
                elif not (local_review_changed and not summary_changed):
                    for n in review_changes:
                        _put(merged, n, changes[n])

        for name, external in changes.items():
            if name in _REVIEW_GROUP:
                continue
            local = row.get(name, _MISSING)
            original = base_row.get(name, _MISSING)
            if isinstance(prev_row, dict) and not _same(local, prev_row.get(name, _MISSING)):
                # This run changed the field after its previous incremental write.
                continue
            if _same(local, original) or _prefer_external(name, local, external, role):
                _put(merged, name, external)
        external_row = state.external_rows.get(key)
        if isinstance(external_row, dict):
            _reconcile_steam_match(
                merged,
                base_row,
                row,
                external_row,
                prev_row if isinstance(prev_row, dict) else None,
            )
        result_rows.append(merged)

    for key, row in state.added.items():
        if key not in out_rows and key not in state.removed:
            result_rows.append(row)

    result = dict(output)
    for name, external in state.meta.items():
        local = output.get(name, _MISSING)
        original = base.get(name, _MISSING)
        if _same(local, original):
            _put(result, name, external)
        elif role == "enrich" and name != "game_count":
            _put(result, name, external)
    result["games"] = result_rows
    if "game_count" in result and len(result_rows) != len(output.get("games") or []):
        original_count = output.get("game_count")
        if isinstance(original_count, int):
            result["game_count"] = max(0, original_count + len(result_rows) - len(output["games"]))
    return result


def restore_catalog_row(path: Path, row: dict) -> dict:
    """Apply concurrent changes to a carried row restored after an Undo.

    Called while ``write_merged`` holds the catalog lock.
    """
    state = _states.get(_key(path)) if _is_catalog(path) else None
    if state is None or not state.changed:
        return row
    ident = next(iter(_index([row])))
    if ident in state.removed:
        return row
    merged = _merge(state, {"games": [row]})
    return merged["games"][0] if merged["games"] else row


def write_merged(
    path: Path,
    text: str,
    writer: Callable[[Path, str], Any],
    transform: Callable[[str], str] | None = None,
) -> None:
    """Write ``text``, merging changes made to the catalog since this run read it."""
    def write_final(p: Path, t: str) -> str:
        if transform is not None:
            t = transform(t)
        writer(p, t)
        return t

    if not _is_catalog(path):
        write_final(path, text)
        return
    key = _key(path)
    with catalog_lock(path):
        state = _states.get(key)
        output = _parse(text)
        if state is None or output is None:
            write_final(path, text)
            return

        if path.exists():
            raw = Path(path).read_text(encoding="utf-8")
            current = _parse(raw)
            if current is None:
                # Do not discard a catalog another process may have replaced
                # with unreadable content.
                raise ValueError(f"Cannot merge unreadable catalog {path.name}")
        else:
            current = None

        if current is not None and current != state.expected:
            _record_external(state, state.expected, current)

        final_text = text
        final_doc = output
        if state.changed:
            final_doc = _merge(state, output)
            final_text = json.dumps(final_doc, indent=2, ensure_ascii=False)
        written_text = write_final(path, final_text)
        if written_text != final_text:
            final_doc = _parse(written_text) or final_doc
        state.expected = final_doc
        state.previous_output = output
        state.written = True
