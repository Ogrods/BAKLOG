"""Deal alert diff engine: wishlist price drops and new free claims.

Compares ``itad_prices.json`` and ``free_claims.json`` against a per-profile
snapshot in ``cache/deal_alerts.json`` and queues events for the tray to show.
Pure file logic, no HTTP or threads of its own. Public entry points never raise:
a broken alert must not fail a fetcher, the scheduler, or server boot.

Rules:
- First sight of a source seeds the snapshot and emits nothing.
- Event ids (``drop:<key>:<cents>``, ``claim:<sorted keys>``) are recorded in
  ``emitted`` so re-scanning the same files is inert.
- Only ``match == "appid"`` price rows alert (fuzzy title matches can be wrong
  and the ITAD lookup cache never expires).
- Pending is capped and expires, so a machine asleep for a month does not
  produce a wall of stale notifications.
"""

from __future__ import annotations

import json
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fetchers.registry import WISHLIST_JSON_BY_KEY
from shared.free_claims_sources import claim_match_keys
from shared.fx import parse_price_amount
from shared.profile_paths import catalog_path, free_claims_path, itad_path, profile_cache_dir
from shared.safe_write import atomic_write_text
from shared.wishlist_keys import steam_appid_for, wishlist_lookup_key

STATE_VERSION = 1
MAX_PENDING = 25
MAX_EMITTED = 200
MAX_SEEN_CLAIM_KEYS = 2000
PRICE_EVENT_TTL = timedelta(days=7)
# Same threshold as applyItadPriceSnapshot in js/deals.js.
DROP_EPSILON = 0.009
NATIVE_CONSOLE_SHOPS = {
    "wishlistPsn": "PlayStation",
    "wishlistXbox": "Xbox",
    "wishlistNintendo": "Nintendo",
}

_LOCK = threading.Lock()

State = dict[str, Any]
Event = dict[str, Any]


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _log(msg: str) -> None:
    print(f"[deal_alerts] {msg}", file=sys.stderr, flush=True)


def state_path(profile_id: str | None = None) -> Path:
    return profile_cache_dir(profile_id=profile_id) / "deal_alerts.json"


def empty_state() -> State:
    return {
        "version": STATE_VERSION,
        "seeded_at": None,
        "seeded": {},
        "price_snapshot": {},
        "seen_claim_keys": [],
        "pending": [],
        "emitted": {},
    }


def _normalize(raw: Any) -> State:
    state = empty_state()
    if not isinstance(raw, dict) or raw.get("version") != STATE_VERSION:
        return state
    for key, kind in (
        ("seeded", dict),
        ("price_snapshot", dict),
        ("seen_claim_keys", list),
        ("pending", list),
        ("emitted", dict),
    ):
        if isinstance(raw.get(key), kind):
            state[key] = raw[key]
    if isinstance(raw.get("recent_price_alerts"), list):
        state["recent_price_alerts"] = [
            e for e in raw["recent_price_alerts"] if isinstance(e, dict)
        ]
    if isinstance(raw.get("seeded_at"), str):
        state["seeded_at"] = raw["seeded_at"]
    state["pending"] = [e for e in state["pending"] if isinstance(e, dict) and e.get("id")]
    return state


def load_state(profile_id: str | None = None) -> State:
    """Read state; a missing or corrupt file rebuilds from empty."""
    path = state_path(profile_id)
    try:
        return _normalize(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return empty_state()
    except (OSError, ValueError) as exc:
        _log(f"state unreadable, starting fresh: {exc}")
        return empty_state()


def save_state(state: State, profile_id: str | None = None) -> None:
    path = state_path(profile_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(state, indent=2, ensure_ascii=False))


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _to_price(value: Any) -> float | None:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if price >= 0 else None


def _queue(state: State, event: Event) -> bool:
    if event["id"] in state["emitted"]:
        return False
    state["pending"].append(event)
    state["emitted"][event["id"]] = event["created_at"]
    return True


def scan_prices(state: State, itad_doc: dict | None, *, emit: bool = True, now: datetime | None = None) -> list[Event]:
    """Diff appid-matched ITAD rows against the snapshot; always refresh the snapshot."""
    by_key = itad_doc.get("by_key") if isinstance(itad_doc, dict) else None
    if not isinstance(by_key, dict):
        return []
    now = now or _now()
    snapshot: dict = state["price_snapshot"]
    events: list[Event] = []
    for key, row in by_key.items():
        # Library rows (fetch_itad --include-library) are owned games, not wishlist drops.
        if not str(key).startswith("wishlist:"):
            continue
        if not isinstance(row, dict) or row.get("match") != "appid":
            continue
        price = _to_price(row.get("price"))
        if price is None:
            continue
        prev = snapshot.get(key)
        old = _to_price(prev.get("price")) if isinstance(prev, dict) else None
        currency = row.get("currency")
        # A region/currency switch is not a price drop; re-baseline silently.
        same_currency = isinstance(prev, dict) and prev.get("currency") == currency
        snapshot[key] = {"price": price, "cut": row.get("cut"), "currency": currency}
        if not emit or old is None or not same_currency or not price < old - DROP_EPSILON:
            continue
        event = {
            "id": f"drop:{key}:{round(price * 100)}",
            "kind": "price_drop",
            "key": key,
            "title": str(row.get("title") or "").strip(),
            "price": price,
            "was": old,
            "cut": row.get("cut"),
            "shop": row.get("shop"),
            "currency": row.get("currency"),
            "price_str": row.get("price_str"),
            "url": row.get("url"),
            "created_at": _iso(now),
        }
        if event["title"] and _queue(state, event):
            events.append(event)
    return events


def _native_console_catalogs(profile_id: str | None = None) -> dict[str, Path]:
    return {
        key: catalog_path(WISHLIST_JSON_BY_KEY[key], profile_id=profile_id)
        for key in NATIVE_CONSOLE_SHOPS
    }


def _native_amount_and_currency(row: dict) -> tuple[float | None, str | None]:
    native_price = row.get("price_native") if row.get("price_native") not in (None, "") else row.get("price")
    native_ccy = row.get("currency_native") or row.get("currency")
    if isinstance(native_price, str) and native_price.strip().lower() == "free":
        amount = 0.0
    else:
        amount = parse_price_amount(
            native_price, currency=str(native_ccy).strip().upper() if native_ccy else None
        )
    currency = str(native_ccy).strip().upper() if native_ccy else None
    return amount, currency


def scan_native_console_prices(
    state: State,
    catalogs: dict[str, dict | None],
    *,
    emit: bool = True,
    now: datetime | None = None,
) -> list[Event]:
    """Diff native PSN/Xbox/Nintendo wishlist prices. Snapshot keys use a native: prefix."""
    now = now or _now()
    snapshot: dict = state["price_snapshot"]
    events: list[Event] = []
    for fetcher_key, shop in NATIVE_CONSOLE_SHOPS.items():
        doc = catalogs.get(fetcher_key)
        games = doc.get("games") if isinstance(doc, dict) else None
        if not isinstance(games, list):
            continue
        for row in games:
            if not isinstance(row, dict):
                continue
            lookup = wishlist_lookup_key(fetcher_key, row)
            if not lookup:
                continue
            key = f"native:{lookup}"
            amount, currency = _native_amount_and_currency(row)
            if amount is None:
                continue
            prev = snapshot.get(key)
            old = _to_price(prev.get("price")) if isinstance(prev, dict) else None
            same_currency = isinstance(prev, dict) and prev.get("currency") == currency
            snapshot[key] = {
                "price": amount,
                "cut": row.get("discount_percent"),
                "currency": currency,
            }
            if not emit or old is None or not same_currency or not amount < old - DROP_EPSILON:
                continue
            title = str(row.get("name") or "").strip()
            event = {
                "id": f"drop:{key}:{round(amount * 100)}",
                "kind": "price_drop",
                "key": key,
                "title": title,
                "price": amount,
                "was": old,
                "cut": row.get("discount_percent"),
                "shop": shop,
                "currency": currency,
                "price_str": row.get("price_native") or row.get("price"),
                "url": row.get("store_url"),
                "created_at": _iso(now),
            }
            if event["title"] and _queue(state, event):
                events.append(event)
    return events


def scan_claims(
    state: State,
    claims_doc: dict | None,
    *,
    pro: bool,
    emit: bool = True,
    now: datetime | None = None,
) -> list[Event]:
    """Queue claims whose stable match keys were never seen; always extend seen keys."""
    items = claims_doc.get("items") if isinstance(claims_doc, dict) else None
    if not isinstance(items, list):
        return []
    now = now or _now()
    seen: list = state["seen_claim_keys"]
    seen_set = set(seen)
    events: list[Event] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        keys = claim_match_keys(item)
        if not keys:
            continue
        is_new = seen_set.isdisjoint(keys)
        for k in sorted(keys - seen_set):
            seen.append(k)
            seen_set.add(k)
        if not emit or not is_new:
            continue
        if item.get("premium_only") and not pro:
            continue
        ends = _parse_iso(item.get("ends_at"))
        if ends is not None and ends <= now:
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        event = {
            "id": "claim:" + "|".join(sorted(keys)),
            "kind": "free_claim",
            "title": title,
            "store": item.get("store"),
            "ends_at": item.get("ends_at"),
            "claim_url": item.get("claim_url"),
            "created_at": _iso(now),
        }
        if _queue(state, event):
            events.append(event)
    if len(seen) > MAX_SEEN_CLAIM_KEYS:
        del seen[: len(seen) - MAX_SEEN_CLAIM_KEYS]
    return events


def _event_live(event: Event, now: datetime) -> bool:
    if event.get("kind") == "free_claim":
        ends = _parse_iso(event.get("ends_at"))
        return ends is None or ends > now
    created = _parse_iso(event.get("created_at"))
    return created is not None and now - created <= PRICE_EVENT_TTL


def trim(state: State, now: datetime | None = None) -> None:
    now = now or _now()
    pending = [e for e in state["pending"] if _event_live(e, now)]
    state["pending"] = pending[-MAX_PENDING:]
    emitted: dict = state["emitted"]
    if len(emitted) > MAX_EMITTED:
        newest = sorted(emitted.items(), key=lambda kv: str(kv[1]))[-MAX_EMITTED:]
        state["emitted"] = dict(newest)


_WISHLIST_PREFIXES = (
    ("gog-", "wishlistGog"),
    ("epic-", "wishlistEpic"),
    ("psn-", "wishlistPsn"),
    ("ubisoft-", "wishlistUbisoft"),
    ("xbox-", "wishlistXbox"),
    ("nintendo-", "wishlistNintendo"),
    ("humble-", "wishlistHumble"),
)


def _event_lookup(event: Event) -> str:
    key = str(event.get("key") or "")
    return key[len("native:"):] if key.startswith("native:") else key


class _AlertContext:
    """Current profile catalogs, read once per scan or delivery."""

    def __init__(self, profile_id: str | None):
        self.profile_id = profile_id
        self.catalogs: dict[str, dict[str, dict] | None] = {}
        self.rows: dict[str, tuple[str, dict]] = {}
        for fetcher, filename in WISHLIST_JSON_BY_KEY.items():
            doc = _read_json(catalog_path(filename, profile_id=profile_id))
            games = doc.get("games") if isinstance(doc, dict) else None
            if not isinstance(games, list):
                self.catalogs[fetcher] = None
                continue
            index: dict[str, dict] = {}
            for row in games:
                if isinstance(row, dict):
                    key = wishlist_lookup_key(fetcher, row)
                    if key:
                        index[key] = row
                        self.rows[key] = (fetcher, row)
            self.catalogs[fetcher] = index
        doc = _read_json(itad_path(profile_id=profile_id))
        by_key = doc.get("by_key") if isinstance(doc, dict) else None
        self.itad = by_key if isinstance(by_key, dict) else None

    def identity(self, event: Event) -> tuple[str, int | None, str]:
        key = _event_lookup(event)
        found = self.rows.get(key)
        appid = steam_appid_for(found[0], found[1]) if found else None
        if appid is None and key.startswith("wishlist:"):
            suffix = key[len("wishlist:"):]
            if suffix.isdigit():
                appid = int(suffix)
        title = str(event.get("title") or "").strip()
        normalized = " ".join(title.casefold().replace("™", "").replace("®", "").split())
        return key, appid, normalized

    def same_game(self, a: Event, b: Event) -> bool:
        ka, aa, ta = self.identity(a)
        kb, ab, tb = self.identity(b)
        if ka and ka == kb:
            return True
        if aa is not None and ab is not None:
            return aa == ab
        return bool(ta and ta == tb)

    def current(self, event: Event) -> bool:
        if event.get("kind") != "price_drop":
            return True
        key = _event_lookup(event)
        if not key.startswith("wishlist:"):
            return True
        suffix = key[len("wishlist:"):]
        fetcher = "wishlistSteam"
        for prefix, candidate in _WISHLIST_PREFIXES:
            if suffix.startswith(prefix):
                fetcher = candidate
                break
        catalog = self.catalogs.get(fetcher)
        row = catalog.get(key) if catalog is not None else None
        if catalog is not None and row is None:
            return False
        if row is not None and row.get("stale"):
            return False

        event_price = _to_price(event.get("price"))
        event_currency = str(event.get("currency") or "").strip().upper()
        if str(event.get("key") or "").startswith("native:"):
            if row is None:
                return True
            price, currency = _native_amount_and_currency(row)
            if price is None:
                return True
        else:
            if self.itad is None:
                return True
            deal = self.itad.get(key)
            if not isinstance(deal, dict):
                return False
            price = _to_price(deal.get("price"))
            currency = deal.get("currency")
            if price is None:
                return False
        current_currency = str(currency or "").strip().upper()
        if event_currency and current_currency and event_currency != current_currency:
            return False
        if event_price is not None and price > event_price + DROP_EPSILON:
            return False
        return True


def _is_further_drop(event: Event, previous: Event, profile_id: str | None) -> bool:
    price = _to_price(event.get("price"))
    old = _to_price(previous.get("price"))
    if price is None or old is None:
        return False
    cur = str(event.get("currency") or "").strip().upper()
    old_cur = str(previous.get("currency") or "").strip().upper()
    if cur and old_cur and cur != old_cur:
        from shared.fx import convert, load_fx_rates

        rates = load_fx_rates(profile_id=profile_id)
        if not rates:
            return False
        converted = convert(price, cur, old_cur, rates)
        if converted is None:
            return False
        price = converted
    return price < old - DROP_EPSILON


def _dedupe_price_alerts(
    state: State, new_events: list[Event], ctx: _AlertContext, now: datetime
) -> int:
    """Suppress repeated alerts for one game reported by ITAD and native stores."""
    recent: list[Event] = []
    for event in state.get("recent_price_alerts", []):
        created = _parse_iso(event.get("created_at"))
        if created is not None and now - created <= PRICE_EVENT_TTL:
            recent.append(event)

    new_ids = {e["id"] for e in new_events}
    # Include alerts queued before this version, which have no recent-alert record.
    known = {e.get("id") for e in recent}
    for event in state["pending"]:
        if (
            event.get("kind") == "price_drop"
            and event.get("id") not in known
            and event.get("id") not in new_ids
        ):
            recent.append(dict(event))
            known.add(event.get("id"))

    suppressed: set[str] = set()
    for event in new_events:
        duplicate = None
        for previous in reversed(recent):
            if previous.get("key") == event.get("key") or not ctx.same_game(event, previous):
                continue
            # A previous alert that is still pending but no longer valid should
            # not hide a new, valid deal from another source.
            pending = any(p.get("id") == previous.get("id") for p in state["pending"])
            if pending and not ctx.current(previous):
                continue
            duplicate = previous
            break
        if duplicate is not None and not _is_further_drop(event, duplicate, ctx.profile_id):
            suppressed.add(event["id"])
            continue
        if duplicate is not None:
            # Replace an undelivered alert with the better price.
            state["pending"] = [
                p
                for p in state["pending"]
                if not (
                    p.get("kind") == "price_drop"
                    and p.get("id") != event["id"]
                    and ctx.same_game(event, p)
                )
            ]
        recent.append(dict(event))

    if suppressed:
        state["pending"] = [e for e in state["pending"] if e.get("id") not in suppressed]
    if recent or "recent_price_alerts" in state:
        state["recent_price_alerts"] = recent[-MAX_EMITTED:]
    return len(new_events) - len(suppressed)


def _default_pro() -> bool:
    try:
        from shared.entitlement import is_pro_background

        return bool(is_pro_background())
    except Exception:
        return False


def alerts_enabled(profile_id: str | None = None) -> bool:
    """Pro plan and the ``dealAlertsEnabled`` opt-in (off by default)."""
    try:
        from shared.pro_settings import read_pro_settings

        if read_pro_settings(profile_id=profile_id).get("dealAlertsEnabled") is not True:
            return False
    except Exception:
        return False
    return _default_pro()


def scan(
    profile_id: str | None = None,
    *,
    pro: bool | None = None,
    enabled: bool | None = None,
    now: datetime | None = None,
) -> int:
    """Scan both sources and persist; returns the number of newly queued events.

    While alerts are off the snapshot still refreshes but nothing is queued, so
    turning alerts on later never replays drops that happened in the meantime.
    """
    try:
        now = now or _now()
        itad_doc = _read_json(itad_path(profile_id=profile_id))
        claims_doc = _read_json(free_claims_path(profile_id=profile_id))
        native_docs = {
            key: _read_json(path)
            for key, path in _native_console_catalogs(profile_id).items()
        }
        is_pro = _default_pro() if pro is None else pro
        emit = alerts_enabled(profile_id) if enabled is None else enabled
        with _LOCK:
            state = load_state(profile_id)
            before = json.dumps(state, sort_keys=True)
            seeded: dict = state["seeded"]
            queued = 0
            price_events: list[Event] = []
            if itad_doc is not None:
                price_events += scan_prices(state, itad_doc, emit=emit and "prices" in seeded, now=now)
                seeded.setdefault("prices", _iso(now))
            if claims_doc is not None:
                queued += len(scan_claims(state, claims_doc, pro=is_pro, emit=emit and "claims" in seeded, now=now))
                seeded.setdefault("claims", _iso(now))
            if any(doc is not None for doc in native_docs.values()):
                price_events += (
                    scan_native_console_prices(
                        state,
                        native_docs,
                        emit=emit and "native_console" in seeded,
                        now=now,
                    )
                )
                seeded.setdefault("native_console", _iso(now))
            if price_events:
                queued += _dedupe_price_alerts(
                    state, price_events, _AlertContext(profile_id), now
                )
            if seeded and not state["seeded_at"]:
                state["seeded_at"] = _iso(now)
            trim(state, now)
            if json.dumps(state, sort_keys=True) != before:
                save_state(state, profile_id)
            return queued
    except Exception as exc:
        _log(f"scan failed: {exc}")
        return 0


def take_pending(limit: int | None = None, profile_id: str | None = None) -> list[Event]:
    """Live pending events, oldest first. Does not remove them; call ack()."""
    try:
        with _LOCK:
            state = load_state(profile_id)
        now = _now()
        live = [e for e in state["pending"] if _event_live(e, now)]
        if any(e.get("kind") == "price_drop" for e in live):
            ctx = _AlertContext(profile_id)
            current: list[Event] = []
            for event in live:
                if not ctx.current(event):
                    continue
                if event.get("kind") == "price_drop":
                    duplicate_at = next(
                        (
                            i
                            for i, other in enumerate(current)
                            if other.get("kind") == "price_drop"
                            and other.get("key") != event.get("key")
                            and ctx.same_game(event, other)
                        ),
                        None,
                    )
                    if duplicate_at is not None:
                        if _is_further_drop(event, current[duplicate_at], profile_id):
                            current[duplicate_at] = event
                        continue
                current.append(event)
            live = current
        return live if limit is None else live[: max(0, limit)]
    except Exception as exc:
        _log(f"take_pending failed: {exc}")
        return []


def ack(ids: list[str], profile_id: str | None = None) -> int:
    """Remove acknowledged events from pending; returns how many were removed."""
    try:
        wanted = {str(i) for i in ids if i}
        if not wanted:
            return 0
        with _LOCK:
            state = load_state(profile_id)
            before = len(state["pending"])
            state["pending"] = [e for e in state["pending"] if e.get("id") not in wanted]
            removed = before - len(state["pending"])
            if removed:
                save_state(state, profile_id)
            return removed
    except Exception as exc:
        _log(f"ack failed: {exc}")
        return 0
