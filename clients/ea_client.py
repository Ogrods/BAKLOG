"""EA App (Juno) library client — queries Juno GraphQL with a JUNO_PC_CLIENT Bearer token."""

from __future__ import annotations

import time
from typing import Any

import requests

from shared.http_error_snippet import http_error_snippet

GRAPHQL_URL = "https://service-aggregation-layer.juno.ea.com/graphql"

# Storefronts queried and merged so EA purchases + Steam/Epic-linked EA entitlements appear.
JUNO_STOREFRONTS: tuple[str, ...] = ("EA", "STEAM", "EPIC")

REAL_OWNERSHIP = frozenset({
    "UNKNOWN",
    "ASSOCIATION",
    "PURCHASE",
    "REDEMPTION",
    "GIFT_RECEIPT",
    "ENTITLEMENT_GRANT",
    "DIRECT_ENTITLEMENT",
    "PRE_ORDER_PURCHASE",
    "STEAM",
    "EPIC",
})
EA_PLAY_OWNERSHIP = frozenset({
    "VAULT",
    "STEAM_VAULT",
    "STEAM_SUBSCRIPTION",
    "EPIC_VAULT",
    "EPIC_SUBSCRIPTION",
})
XGP_ONLY = frozenset({"XGP_VAULT"})

PLAY_TIMES_QUERY = """
query GetGamePlayTimes($gameSlugs: [String!]!) {
  me {
    recentGames(gameSlugs: $gameSlugs) {
      items {
        gameSlug
        totalPlayTimeSeconds
        lastSessionEndDate
      }
    }
  }
}
"""

REQUEST_DELAY_SEC = 0.15
PLAY_TIMES_BATCH_SIZE = 75
MAX_PAGES_PER_STOREFRONT = 40


def _build_owned_games_query(storefront: str, *, rich_fields: bool = True) -> str:
    """Build getPreloadedOwnedGames with an unquoted GraphQL Storefront enum."""
    if storefront not in JUNO_STOREFRONTS:
        raise ValueError(f"Unsupported Juno storefront enum: {storefront!r}")
    product_selection = (
        """
        product {
          id
          name
          gameSlug
          baseItem {
            gameType
            isLauncher
          }
          gameProductUser {
            ownershipMethods
          }
        }
        """
        if rich_fields
        else """
        product {
          name
          gameSlug
        }
        """
    )
    return f"""
query getPreloadedOwnedGames($limit: Int!, $next: String!) {{
  me {{
    ownedGameProducts(
      locale: "DEFAULT"
      paging: {{ limit: $limit, next: $next }}
      entitlementEnabled: true
      storefronts: [{storefront}]
      platforms: [PC]
    ) {{
      next
      items {{
        originOfferId
        {product_selection}
      }}
    }}
  }}
}}
"""


# Default single-storefront query kept as a module constant for any external test imports.
OWNED_GAMES_QUERY = _build_owned_games_query("EA", rich_fields=False)


class EaAuthError(Exception):
    pass


class EaCaptureError(Exception):
    """EA Desktop is running or session present, but token could not be captured/validated."""


class EaClient:
    def __init__(
        self,
        access_token: str = "",
        cookies: list[dict] | dict | None = None,
    ) -> None:
        _ = cookies  # Retained in signature for backward compatibility.
        token = (access_token or "").strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise EaAuthError(
                "No EA App access token available — launch the EA App (signed in) and refresh."
            )
        self._access_token = token
        self._last_request = 0.0
        self.session = requests.Session()
        self.session.headers.update(
            {
                # Desktop Chrome UA required — Akamai rejects/hangs default python-requests UA.
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept": "application/json",
                "Content-Type": "application/json",
                "x-client-id": "EAX-JUNO-CLIENT",
                "x-sal-features": "cn-hkd",
                "Authorization": f"Bearer {token}",
            }
        )

    def _throttle(self) -> None:
        elapsed = time.time() - self._last_request
        if elapsed < REQUEST_DELAY_SEC:
            time.sleep(REQUEST_DELAY_SEC - elapsed)
        self._last_request = time.time()

    def _raise_graphql_errors(self, data: dict[str, Any], resp: requests.Response) -> None:
        if resp.status_code in (401, 403):
            raise EaAuthError(
                f"EA GraphQL unauthorized ({resp.status_code}) — launch the EA App (signed in) and refresh."
            )
        if resp.status_code >= 400:
            raise EaAuthError(f"EA GraphQL {http_error_snippet(resp, max_len=300)}")
        errors = data.get("errors")
        if errors:
            err = errors[0] if isinstance(errors[0], dict) else {}
            code = ((err.get("extensions") or {}).get("code") or "").upper()
            msg = str(err.get("message") or "")
            if code in ("UNAUTHENTICATED", "FORBIDDEN") or "not authenticated" in msg.lower():
                raise EaAuthError(
                    "EA GraphQL session expired — launch the EA App (signed in) and refresh."
                )
            raise EaAuthError(f"EA GraphQL errors: {errors[:1]}")

    def _graphql_post(
        self,
        operation: str,
        query: str,
        variables: dict[str, Any],
    ) -> dict[str, Any]:
        self._throttle()
        resp = self.session.post(
            GRAPHQL_URL,
            json={
                "operationName": operation,
                "query": query,
                "variables": variables,
            },
            timeout=60,
        )
        # Auth status before body decode so empty 401/403 still exit as auth (4),
        # not a generic transport/non-JSON failure (1).
        if resp.status_code in (401, 403):
            raise EaAuthError(
                f"EA GraphQL unauthorized ({resp.status_code}) — launch the EA App (signed in) and refresh."
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise EaAuthError(
                f"EA GraphQL non-JSON response ({resp.status_code}): {http_error_snippet(resp, max_len=200)}"
            ) from exc
        if not isinstance(data, dict):
            raise EaAuthError("EA GraphQL returned an unexpected payload shape.")
        self._raise_graphql_errors(data, resp)
        return data

    @staticmethod
    def _is_schema_validation_error(exc: EaAuthError) -> bool:
        msg = str(exc).lower()
        return "validation error" in msg or "cannot query field" in msg or "unknown argument" in msg

    def probe_owned_games(self) -> None:
        """Verify Bearer token against Juno with a 1-row query."""
        query = _build_owned_games_query("EA", rich_fields=False)
        root = self._graphql_post(
            "getPreloadedOwnedGames",
            query,
            {"limit": 1, "next": "0"},
        )
        if (root.get("data") or {}).get("me") is None:
            raise EaAuthError("EA GraphQL not authenticated — launch the EA App and sign in.")

    def _fetch_storefront_pages(self, storefront: str, *, rich_fields: bool) -> list[dict[str, Any]]:
        query = _build_owned_games_query(storefront, rich_fields=rich_fields)
        out: list[dict[str, Any]] = []
        cursor = "0"
        seen_cursors: set[str] = set()

        for _ in range(MAX_PAGES_PER_STOREFRONT):
            seen_cursors.add(cursor)
            root = self._graphql_post(
                "getPreloadedOwnedGames",
                query,
                {"limit": 500, "next": cursor},
            )
            me = (root.get("data") or {}).get("me")
            if me is None:
                raise EaAuthError("EA GraphQL returned me=null — token is not authenticated.")
            owned = me.get("ownedGameProducts") or {}
            raw_items = owned.get("items") or []
            batch: list[dict[str, Any]] = []
            for item in raw_items:
                if isinstance(item, dict):
                    tagged = dict(item)
                    tagged.setdefault("_queried_storefront", storefront)
                    batch.append(tagged)
            out.extend(batch)

            nxt = owned.get("next")
            nxt_str = str(nxt).strip() if nxt is not None else ""
            if not nxt_str or nxt_str in seen_cursors or not batch:
                return out
            cursor = nxt_str

        raise EaAuthError(
            f"EA GraphQL storefront {storefront} still had more pages after "
            f"{MAX_PAGES_PER_STOREFRONT}; refusing a partial library."
        )

    def get_owned_games(
        self,
        *,
        storefronts: tuple[str, ...] = JUNO_STOREFRONTS,
    ) -> list[dict[str, Any]]:
        """Query all configured Juno storefronts (EA, STEAM, EPIC) and return combined items."""
        combined: list[dict[str, Any]] = []
        for sf in storefronts:
            try:
                rows = self._fetch_storefront_pages(sf, rich_fields=True)
            except EaAuthError as exc:
                if self._is_schema_validation_error(exc):
                    # Do not fall back to a name-only query: that drops
                    # ownershipMethods / gameType and would publish trials and
                    # XGP-only rows as owned.
                    raise EaAuthError(
                        f"EA GraphQL schema rejected entitlement fields for "
                        f"storefront {sf}; refusing unfiltered library rows. "
                        f"Original error: {exc}"
                    ) from exc
                raise
            combined.extend(rows)
        return combined

    def get_play_times(self, slugs: list[str]) -> list[dict[str, Any]]:
        clean_slugs = [s.strip() for s in slugs if isinstance(s, str) and s.strip()]
        if not clean_slugs:
            return []
        out: list[dict[str, Any]] = []
        for idx in range(0, len(clean_slugs), PLAY_TIMES_BATCH_SIZE):
            chunk = clean_slugs[idx : idx + PLAY_TIMES_BATCH_SIZE]
            root = self._graphql_post(
                "GetGamePlayTimes",
                PLAY_TIMES_QUERY,
                {"gameSlugs": chunk},
            )
            recent = ((root.get("data") or {}).get("me") or {}).get("recentGames") or {}
            items = recent.get("items") or []
            out.extend(i for i in items if isinstance(i, dict))
        return out