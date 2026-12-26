"""Batched Steam Store price lookups, separate from the app-details cache."""

from __future__ import annotations

import time
from typing import Any

import requests

from clients.steam_client import STORE_DELAY_SEC

PRICE_BATCH_SIZE = 50
_URL = "https://store.steampowered.com/api/appdetails"
_RETRYABLE = frozenset({429, 500, 502, 503, 504})


def _throttle(steam: Any, first: bool) -> None:
    if callable(getattr(type(steam), "_throttle_store", None)):
        steam._throttle_store()
    elif not first:
        time.sleep(STORE_DELAY_SEC)


def fetch_steam_prices(steam: Any, appids: list[int]) -> dict[int, dict]:
    """Return price data by app id. Failed or missing lookups are omitted."""
    unique = list(dict.fromkeys(appids))
    out: dict[int, dict] = {}
    consecutive_failures = 0
    first = True
    for start in range(0, len(unique), PRICE_BATCH_SIZE):
        batch = unique[start : start + PRICE_BATCH_SIZE]
        if consecutive_failures >= 2:
            print("  price overlay warning: Steam unavailable; kept remaining cached prices", flush=True)
            break
        try:
            raw = None
            for attempt in range(2):
                _throttle(steam, first)
                first = False
                try:
                    resp = requests.get(
                        _URL,
                        params={
                            "appids": ",".join(str(a) for a in batch),
                            "filters": "price_overview",
                            "l": "english",
                        },
                        timeout=30,
                    )
                    resp.raise_for_status()
                    raw = resp.json()
                    break
                except requests.RequestException as exc:
                    status = exc.response.status_code if exc.response is not None else None
                    retryable = status in _RETRYABLE or isinstance(
                        exc, (requests.ConnectionError, requests.Timeout)
                    )
                    if attempt == 0 and retryable:
                        time.sleep(2)
                        continue
                    raise
            if not isinstance(raw, dict):
                raise ValueError("Steam returned an invalid price response")
            for appid in batch:
                entry = raw.get(str(appid))
                if not isinstance(entry, dict) or not entry.get("success"):
                    continue
                data = entry.get("data")
                if isinstance(data, dict):
                    out[appid] = data
                elif data == []:
                    # Steam returns an empty list for free or unpriced apps.
                    out[appid] = {}
            consecutive_failures = 0
        except (requests.RequestException, ValueError) as exc:
            consecutive_failures += 1
            print(f"  price overlay warning: {exc}", flush=True)
        print(
            f"  Steam prices: {min(start + len(batch), len(unique))}/{len(unique)}",
            flush=True,
        )
    return out
