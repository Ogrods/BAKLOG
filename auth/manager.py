"""Credential resolution, status, and browser-auth orchestration."""

from __future__ import annotations

import contextvars
import os
import re
import shutil
import sys
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from auth.registry import PROVIDERS, spec_for
from auth.runner import SUCCESS_WAIT_SEC, AuthSession, run_browser_auth
from auth.secrets import (
    SecretsCorruptError,
    delete_provider_blob,
    get_provider_blob,
    profile_dir,
    set_provider_blob,
    update_provider_blob,
)
from shared.platform_support import platform_supported
from shared.profile_paths import DEFAULT_PROFILE_ID, auth_dir, epic_cache_dir, get_active_profile_id

# Legacy single-key cookie aliases that _merge_creds also honors.
_LEGACY_ENV_ALIASES: dict[str, tuple[str, ...]] = {
    "battlenet": ("BATTLENET_COOKIE",),
    "nintendo": ("NINTENDO_COOKIE",),
}

ROOT = Path(__file__).resolve().parents[1]


_active_sessions: dict[str, AuthSession] = {}
_sessions_lock = threading.Lock()


def _migrate_unified_epic() -> None:
    """Split a previously-unified epic blob back into epic + epic_wishlist."""
    try:
        epic = get_provider_blob("epic")
    except SecretsCorruptError:
        return
    if not epic.get("EPIC_STORE_COOKIE"):
        return
    wl = get_provider_blob("epic_wishlist")
    wl["EPIC_STORE_COOKIE"] = epic["EPIC_STORE_COOKIE"]
    for key in ("status", "connected_at", "last_verified"):
        if epic.get(key) and not wl.get(key):
            wl[key] = epic[key]
    set_provider_blob("epic_wishlist", wl)
    epic.pop("EPIC_STORE_COOKIE", None)
    set_provider_blob("epic", epic)


_migrate_unified_epic()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _env_fallback_allowed() -> bool:
    """Process .env / exported env vars apply only to the default profile."""
    return get_active_profile_id() == DEFAULT_PROFILE_ID


def _env_fallback(spec_env_keys: tuple[str, ...]) -> dict[str, str]:
    if not _env_fallback_allowed():
        return {}
    out: dict[str, str] = {}
    for key in spec_env_keys:
        val = os.getenv(key, "").strip()
        if val:
            out[key] = val
    return out


def _merge_creds(provider: str) -> dict[str, str]:
    spec = spec_for(provider)
    blob = get_provider_blob(provider)
    out = _env_fallback(spec.env_keys)
    for key in spec.env_keys:
        val = blob.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    # Legacy single-key aliases
    if provider == "battlenet" and blob.get("BATTLENET_COOKIE"):
        out["BATTLENET_COOKIE"] = blob["BATTLENET_COOKIE"]
    if provider == "nintendo" and blob.get("NINTENDO_COOKIE"):
        out["NINTENDO_COOKIE"] = blob["NINTENDO_COOKIE"]
    return out


def get_credentials(provider: str) -> dict[str, str]:
    return _merge_creds(provider)


def resolve_env(key: str, *, provider: str | None = None, allow_process_env: bool = True) -> str:
    """Resolve a credential env var from the active profile's encrypted store.

    When ``allow_process_env`` is False (chip missing-requirements checks), only
    values stored for the active profile count — not process-wide ``.env``.
    """
    if provider:
        creds = _credentials_from_profile_store(provider)
        if creds.get(key):
            return creds[key]
    for pkey, spec in PROVIDERS.items():
        if key in spec.env_keys:
            creds = _credentials_from_profile_store(pkey)
            if creds.get(key):
                return creds[key]
    if allow_process_env and _env_fallback_allowed():
        return os.getenv(key, "").strip()
    return ""


def _credentials_from_profile_store(provider: str) -> dict[str, str]:
    """Credentials from the encrypted blob only (no process .env fallback)."""
    spec = spec_for(provider)
    blob = get_provider_blob(provider)
    out: dict[str, str] = {}
    for key in spec.env_keys:
        val = blob.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    if provider == "battlenet" and blob.get("BATTLENET_COOKIE"):
        out["BATTLENET_COOKIE"] = str(blob["BATTLENET_COOKIE"]).strip()
    if provider == "nintendo" and blob.get("NINTENDO_COOKIE"):
        out["NINTENDO_COOKIE"] = str(blob["NINTENDO_COOKIE"]).strip()
    return out


def _with_profile_secrets(profile_id: str):
    """Point auth.secrets at one profile's auth dir (thread-safe; no BAKLOG_PROFILE mutation)."""
    from contextlib import contextmanager

    import auth.secrets as _secrets

    target_dir = auth_dir(profile_id=profile_id)

    @contextmanager
    def _cm():
        with _secrets._lock:
            saved = (
                _secrets.AUTH_DIR,
                _secrets.SECRETS_FILE,
                _secrets.MASTER_KEY_FILE,
                _secrets._cache,
                _secrets._cache_key,
                _secrets.PROFILE_ID_OVERRIDE,
            )
            _secrets.AUTH_DIR = target_dir
            _secrets.SECRETS_FILE = target_dir / "secrets.bin"
            _secrets.MASTER_KEY_FILE = target_dir / ".master_key"
            _secrets._cache = None
            _secrets._cache_key = None
            # Derive the HKDF subkey for *this* profile, not the live active one.
            _secrets.PROFILE_ID_OVERRIDE = profile_id
            try:
                yield
            finally:
                (
                    _secrets.AUTH_DIR,
                    _secrets.SECRETS_FILE,
                    _secrets.MASTER_KEY_FILE,
                    _secrets._cache,
                    _secrets._cache_key,
                    _secrets.PROFILE_ID_OVERRIDE,
                ) = saved

    return _cm()


def profile_credentials_env(profile_id: str) -> dict[str, str]:
    """All env keys from encrypted stores for one profile (no process .env)."""
    out: dict[str, str] = {}
    with _with_profile_secrets(profile_id):
        for provider in PROVIDERS:
            out.update(_credentials_from_profile_store(provider))
    return out


def subprocess_env_for_profile(
    profile_id: str, *, fetcher_key: str | None = None
) -> dict[str, str]:
    """Minimal subprocess environment: system paths + profile-scoped credentials.

    When ``fetcher_key`` is set, only credential env keys for providers that
    satisfy that fetcher are injected (least privilege). Omit ``fetcher_key``
    to pass all profile credentials (CLI / connection probes).
    """
    env: dict[str, str] = {
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
        "BAKLOG_PROFILE": profile_id,
    }
    for k in (
        "PATH",
        "HOME",
        "USERPROFILE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "APPDATA",
        "LOCALAPPDATA",
        "COMSPEC",
        "LANG",
        "LC_ALL",
        # Linux/desktop session: headed CDP fetchers (Amazon retry, etc.) need the
        # same display as the server started from Start BAKLOG.sh. Whitelist stays
        # tight otherwise - credentials are still least-privilege below.
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XAUTHORITY",
        "XDG_RUNTIME_DIR",
        "XDG_SESSION_TYPE",
        "DBUS_SESSION_BUS_ADDRESS",
    ):
        v = os.environ.get(k)
        if v:
            env[k] = v
    creds = profile_credentials_env(profile_id)
    if fetcher_key:
        allow = _credential_env_keys_for_fetcher(fetcher_key)
        if allow is not None:
            creds = {k: v for k, v in creds.items() if k in allow}
    env.update(creds)
    if fetcher_key == "ea":
        with _with_profile_secrets(profile_id):
            env["BAKLOG_EA_CONNECTION_GENERATION"] = connection_generation(get_provider_blob("ea"))
    from shared.install_paths import bundle_root, data_root

    env["BAKLOG_DATA_DIR"] = str(data_root().resolve())
    root = str(bundle_root().resolve())
    existing = env.get("PYTHONPATH", "").strip()
    env["PYTHONPATH"] = root if not existing else f"{root}{os.pathsep}{existing}"
    return env


def _credential_env_keys_for_fetcher(fetcher_key: str) -> set[str] | None:
    """Allowed secret env keys for a fetcher run, or None to pass all credentials.

    Returns an empty set for known no-credential jobs (claims builders, HLTB).
    Returns None only when the key is unrecognized so we do not break custom/admin jobs.
    """
    from auth.registry import PROVIDERS
    from fetchers.registry import AUTH_PROVIDER_BY_KEY, ENRICH_FETCHER_KEYS

    key = (fetcher_key or "").strip()
    if not key:
        return None

    # Enrich / claims jobs that do not need store secrets.
    if key in ("hltb", "freeClaims", "claimSources", "buildFreeClaims"):
        return set()

    providers: list[str] = []
    primary = AUTH_PROVIDER_BY_KEY.get(key)
    if primary:
        providers.append(primary)
    for pid, spec in PROVIDERS.items():
        if key in (spec.fetcher_keys or ()) and pid not in providers:
            providers.append(pid)

    # Steam enrich scripts share the Steam Web API key.
    if key in ENRICH_FETCHER_KEYS and key.startswith("steam"):
        if "steam" not in providers:
            providers.append("steam")
    if key == "protondb" and "steam" not in providers:
        providers.append("steam")

    if not providers:
        # Unknown key: keep prior behavior (all creds) rather than break a run.
        return None

    allowed: set[str] = set()
    for pid in providers:
        spec = PROVIDERS.get(pid)
        if spec:
            allowed.update(spec.env_keys)
    return allowed


def _local_data_present(provider: str, blob: dict[str, Any]) -> bool:
    """True when the on-disk launcher/app database or session for a local provider exists."""
    if provider == "amazon":
        env_dir = ""
        if _env_fallback_allowed():
            env_dir = os.getenv("AMAZON_GAMES_SQL_DIR", "").strip()
        env_dir = env_dir or (blob.get("AMAZON_GAMES_SQL_DIR") or "")
        if isinstance(env_dir, str):
            env_dir = env_dir.strip()
        if env_dir:
            sql_dir = Path(env_dir)
        elif sys.platform != "win32":
            return False
        else:
            from clients.amazon_client import default_sql_dir

            sql_dir = default_sql_dir()
        entitlements = sql_dir / "Entitlements.sqlite"
        return entitlements.is_file()

    if provider == "gog_galaxy":
        env_db = ""
        if _env_fallback_allowed():
            env_db = os.getenv("GOG_GALAXY_DB", "").strip()
        env_db = env_db or (blob.get("GOG_GALAXY_DB") or "")
        if isinstance(env_db, str) and env_db.strip() and Path(env_db.strip()).is_file():
            db_path = Path(env_db.strip())
        else:
            from clients.gog_galaxy_client import GogGalaxyError, default_galaxy_db

            try:
                db_path = default_galaxy_db()
            except GogGalaxyError:
                return False
        return db_path.is_file()

    if provider == "itch_local":
        env_db = ""
        if _env_fallback_allowed():
            env_db = os.getenv("ITCH_BUTLER_DB", "").strip()
        env_db = env_db or (blob.get("ITCH_BUTLER_DB") or "")
        if isinstance(env_db, str) and env_db.strip() and Path(env_db.strip()).is_file():
            db_path = Path(env_db.strip())
        else:
            from clients.itch_local_client import default_butler_db

            db_path = default_butler_db()
        return db_path.is_file()

    if provider == "ea":
        if sys.platform != "win32":
            return False
        from clients.ea_session import ea_desktop_running, is_ea_token_fresh

        tok = str(blob.get("EA_BEARER_TOKEN") or "").strip()
        if tok and is_ea_token_fresh(tok):
            return True
        # Installed-only is not a usable session - the app must be running (or a
        # fresh cached token must already be present).
        return ea_desktop_running()

    return False


def _provider_state(provider: str) -> str:
    """Return one of: connected | unverified | expired | disconnected.

    - "connected" only when the user has explicitly signed in / saved keys
      via the Connections page (stored blob has status=connected).
    - "unverified" when credentials exist only in legacy `.env` and we have
      no record that they currently work. The user should re-sign-in.
    - "expired" when a fetcher previously reported an auth failure.
    - "disconnected" when nothing is available.
    """
    blob = get_provider_blob(provider)
    explicit = blob.get("status")
    spec = spec_for(provider)

    # Platform-restricted providers (e.g. Amazon Games on Windows) must never
    # import their OS-specific client on an unsupported OS — that import raises
    # and would take down GET /api/auth/status for the whole Connections page.
    if not platform_supported(spec.platforms):
        return "unavailable"

    if spec.kind == "local":
        if blob.get("disabled"):
            return "disconnected"
        # itch.io local DB and EA Desktop are machine-wide; require per-profile opt-in
        # so new profiles do not inherit another profile's catalog on the dashboard.
        if provider == "itch_local" and not blob.get("enabled"):
            return "disconnected"
        if provider == "ea":
            if not (blob.get("enabled") or explicit in ("connected", "expired")):
                return "disconnected"
            if explicit == "expired":
                from clients.ea_session import ea_desktop_running

                # If user just launched EA Desktop to recover, let them refresh cleanly;
                # otherwise keep showing the expired badge + error hint.
                if not ea_desktop_running():
                    return "expired"
        return "connected" if _local_data_present(provider, blob) else "disconnected"

    if explicit == "expired":
        return "expired"
    if explicit == "connected":
        return "connected"

    if spec.kind == "oauth" and provider == "epic":
        session_blob = get_provider_blob("epic_session")
        if session_blob.get("refresh_token"):
            return "connected"
        session_file = epic_cache_dir() / "session.json"
        env_code = os.getenv("EPIC_AUTH_CODE", "").strip() if _env_fallback_allowed() else ""
        if session_file.exists() or env_code:
            return "unverified" if not session_file.exists() else "connected"
        return "disconnected"

    if _env_fallback_allowed() and any(os.getenv(k, "").strip() for k in spec.env_keys):
        return "unverified"
    return "disconnected"


def get_status() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key, spec in PROVIDERS.items():
        blob = get_provider_blob(key)
        state = _provider_state(key)
        rows.append(
            {
                "key": key,
                "label": spec.label,
                "kind": spec.kind,
                "description": spec.description,
                "tips": list(spec.tips),
                "status": state,
                "connected_at": blob.get("connected_at"),
                "last_verified": blob.get("last_verified"),
                "last_error": blob.get("last_error"),
                "expiry_days": spec.expiry_days,
                "platforms": list(spec.platforms),
                "available": platform_supported(spec.platforms),
                "form_fields": [
                    {"key": f.key, "label": f.label, "secret": f.secret, "placeholder": f.placeholder}
                    for f in spec.form_fields
                ],
                "fetcher_keys": list(spec.fetcher_keys),
            }
        )
    return rows


def _can_update_connection_status(provider: str, blob: dict[str, Any]) -> bool:
    if blob.get("disabled"):
        return False
    if blob:
        return True
    # Legacy .env credentials and Epic sessions live outside the provider blob.
    spec = PROVIDERS.get(provider)
    if spec is None:
        return False
    if _env_fallback(spec.env_keys):
        return True
    if provider == "battlenet" and _env_fallback(("BATTLENET_COOKIE",)):
        return True
    if provider == "nintendo" and _env_fallback(("NINTENDO_COOKIE",)):
        return True
    if provider == "epic":
        return bool(get_provider_blob("epic_session").get("refresh_token")) or epic_cache_dir().joinpath(
            "session.json"
        ).exists()
    return False


def mark_invalid(
    provider: str, *, error: str | None = None, generation: str | None = None
) -> None:
    def _mutate(blob: dict[str, Any]) -> dict[str, Any] | None:
        if generation is not None and connection_generation(blob) != generation:
            return None
        if not _can_update_connection_status(provider, blob):
            return None
        blob["status"] = "expired"
        blob["last_error"] = error or "Session rejected by provider"
        blob["expired_at"] = _now_iso()
        return blob

    update_provider_blob(provider, _mutate)


def connection_generation(blob: dict[str, Any]) -> str:
    return str(blob.get("connection_generation") or "")


def ea_connection_guard(generation: str):
    """Hold the credential lock while committing data for one EA connection."""
    from contextlib import contextmanager

    import auth.secrets as _secrets

    @contextmanager
    def _cm():
        with _secrets._interprocess_lock():
            blob = get_provider_blob("ea")
            yield not blob.get("disabled") and connection_generation(blob) == generation

    return _cm()


def mark_connected(
    provider: str,
    creds: dict[str, str],
    *,
    clear_error: bool = True,
    profile_id: str | None = None,
) -> None:
    """``profile_id`` must be passed when writing another profile's secrets, so the
    probe strike is cleared on that profile rather than the active one."""

    def _mutate(blob: dict[str, Any]) -> dict[str, Any]:
        _apply_connected(blob, creds, clear_error=clear_error)
        return blob

    update_provider_blob(provider, _mutate)
    _clear_probe_strike(provider, profile_id)


def mark_connected_if_enabled(
    provider: str,
    creds: dict[str, str],
    *,
    extra: dict[str, Any] | None = None,
    profile_id: str | None = None,
    generation: str | None = None,
) -> bool:
    """``mark_connected`` unless the user has disconnected this local provider.

    The ``disabled`` check and the write happen under one cross-process lock, so a
    fetcher still running when the user clicks Disconnect cannot restore the
    credential afterwards. Returns False when skipped.
    """

    def _mutate(blob: dict[str, Any]) -> dict[str, Any] | None:
        if blob.get("disabled"):
            return None
        if generation is not None and connection_generation(blob) != generation:
            return None
        if extra:
            blob.update(extra)
        _apply_connected(blob, creds, clear_error=True)
        return blob

    if update_provider_blob(provider, _mutate) is None:
        return False
    _clear_probe_strike(provider, profile_id)
    return True


def _apply_connected(blob: dict[str, Any], creds: dict[str, str], *, clear_error: bool) -> None:
    blob.update(creds)
    blob["status"] = "connected"
    blob["connected_at"] = blob.get("connected_at") or _now_iso()
    blob["last_verified"] = _now_iso()
    if clear_error:
        blob.pop("last_error", None)
        blob.pop("expired_at", None)


def _clear_probe_strike(provider: str, profile_id: str | None) -> None:
    try:
        from auth.connection_probe import clear_probe_strike
        from shared.profile_paths import get_active_profile_id

        clear_probe_strike(profile_id or get_active_profile_id(), provider)
    except Exception:  # noqa: BLE001 - probe strike reset is best-effort
        pass


def mark_verified(provider: str) -> None:
    """Bump ``last_verified`` without changing connection status or running a fetch."""
    def _mutate(blob: dict[str, Any]) -> dict[str, Any] | None:
        if not _can_update_connection_status(provider, blob):
            return None
        blob["last_verified"] = _now_iso()
        return blob

    update_provider_blob(provider, _mutate)


def has_active_sessions() -> bool:
    """True while a headed browser sign-in worker is still running."""
    with _sessions_lock:
        active = [
            {
                "session_id": sid,
                "provider": s.provider,
                "finished": s._finished.is_set(),
            }
            for sid, s in _active_sessions.items()
            if not s._finished.is_set()
        ]
        result = bool(active)
    return result


def seed_new_profile_auth_defaults(profile_id: str) -> None:
    """Opt machine-wide local sources out on a brand-new profile until Connect."""
    auth_dir(profile_id=profile_id).mkdir(parents=True, exist_ok=True)
    with _with_profile_secrets(profile_id):
        for key, spec in PROVIDERS.items():
            if spec.kind != "local":
                continue
            blob = get_provider_blob(key)
            blob["disabled"] = True
            if key in ("itch_local", "ea"):
                blob.pop("enabled", None)
            set_provider_blob(key, blob)


def migrate_existing_itch_local_opt_in() -> list[str]:
    """Restore itch_local for profiles that already had an itch library before the
    per-profile opt-in gate landed.

    The opt-in requirement (``itch_local.enabled``) silently disconnected itch on
    existing profiles whose blob predates the flag, hiding their whole itch catalog
    from the dashboard. This one-shot, idempotent migration sets ``enabled`` only
    when (a) the profile has a non-empty ``games_itch.json`` and (b) the blob has no
    explicit opt-in decision yet and is not disconnected. New/empty profiles and
    profiles the user explicitly disconnected are left opted out.
    """
    import json

    from shared import profile_paths

    notes: list[str] = []
    try:
        rows = profile_paths.list_profiles()
        profile_ids = [str(p.get("id")) for p in rows if isinstance(p, dict) and p.get("id")]
    except Exception:  # noqa: BLE001 - boot migration must not raise
        profile_ids = []
    if profile_paths.DEFAULT_PROFILE_ID not in profile_ids:
        profile_ids.append(profile_paths.DEFAULT_PROFILE_ID)
    for pid in dict.fromkeys(profile_ids):
        try:
            catalog = profile_paths.catalog_path("games_itch.json", profile_id=pid)
            if not catalog.is_file():
                continue
            doc = json.loads(catalog.read_text(encoding="utf-8"))
            games = doc.get("games") if isinstance(doc, dict) else None
            if not isinstance(games, list) or not games:
                continue
            with _with_profile_secrets(pid):
                blob = get_provider_blob("itch_local")
                if blob.get("disabled") or "enabled" in blob:
                    continue
                blob["enabled"] = True
                set_provider_blob("itch_local", blob)
            notes.append(f"itch_local opted in for existing profile with itch library: {pid}")
        except Exception as exc:  # noqa: BLE001 - never block boot on one profile
            notes.append(f"itch_local opt-in migration skipped for {pid!r}: {exc!r}")
    return notes


def import_env_credentials(*, profile_id: str = DEFAULT_PROFILE_ID) -> list[str]:
    """One-time migration: copy legacy ``.env`` creds into a profile's encrypted blob.

    Writes to ``profile_id``'s ``secrets.bin`` via ``_with_profile_secrets`` so the
    HKDF profile subkey matches the target dir (not only the live active profile).
    Providers already explicitly connected/expired are left untouched. Returns the
    list of provider keys that were imported.
    """
    imported: list[str] = []
    with _with_profile_secrets(profile_id):
        for provider, spec in PROVIDERS.items():
            if spec.kind == "local" or not spec.env_keys:
                continue
            existing = get_provider_blob(provider).get("status")
            if existing in ("connected", "expired"):
                continue
            creds: dict[str, str] = {}
            for key in spec.env_keys:
                val = os.getenv(key, "").strip()
                if val:
                    creds[key] = val
            for alias in _LEGACY_ENV_ALIASES.get(provider, ()):  # legacy cookie names
                val = os.getenv(alias, "").strip()
                if val:
                    creds[alias] = val
            if not creds:
                continue
            mark_connected(provider, creds, profile_id=profile_id)
            imported.append(provider)
    return imported


def credential_env_key_names() -> set[str]:
    """Every env var name that holds a store credential (for legacy .env cleanup).

    Mirrors the selection in ``import_env_credentials``: provider ``env_keys`` for
    non-local providers, plus the legacy single-cookie aliases. Operational config
    keys (``BAKLOG_*``, ``AMAZON_GAMES_SQL_DIR``, etc.) are intentionally excluded
    so they survive the .env migration.
    """
    names: set[str] = set()
    for provider, spec in PROVIDERS.items():
        if spec.kind == "local" or not spec.env_keys:
            continue
        names.update(spec.env_keys)
        names.update(_LEGACY_ENV_ALIASES.get(provider, ()))
    return names


def set_form_credentials(provider: str, fields: dict[str, str]) -> dict[str, Any]:
    spec = spec_for(provider)
    if spec.kind not in ("form", "manual") and not spec.form_fields:
        raise ValueError(f"{provider} does not accept saved credentials")
    cleaned = {k: (v or "").strip() for k, v in fields.items() if k in spec.env_keys}
    missing = [k for k in spec.env_keys if not cleaned.get(k)]
    if missing:
        raise ValueError(f"missing required fields: {', '.join(missing)}")
    if provider == "itch":
        from auth.api_keys import KEY_UNREACHABLE, KEY_VALID, validate_itch_key

        # A network blip must not look like a rejected key — surface a
        # "try again" message and leave the provider's stored state untouched
        # (we only mark_connected on a confirmed-valid key below).
        result = validate_itch_key(cleaned["ITCH_API_KEY"])
        if result == KEY_UNREACHABLE:
            raise ValueError(
                "Couldn't reach itch.io to verify this key — check your connection and try again."
            )
        if result != KEY_VALID:
            raise ValueError("itch.io rejected this API key — copy a fresh key from your API keys page")
    if provider == "itad":
        from auth.api_keys import KEY_UNREACHABLE, KEY_VALID, validate_itad_key

        result = validate_itad_key(cleaned["ITAD_API_KEY"])
        if result == KEY_UNREACHABLE:
            raise ValueError(
                "Couldn't reach IsThereAnyDeal to verify this key — check your connection and try again."
            )
        if result != KEY_VALID:
            raise ValueError(
                "ITAD rejected this API key — copy the API key UUID from isthereanydeal.com/apps/my/"
            )
    if provider == "epic":
        from clients.epic_client import (
            EpicAuthError,
            EpicClient,
            EpicCorrectiveActionError,
            default_epic_cache_dir,
        )

        code = cleaned["EPIC_AUTH_CODE"].strip()
        if len(code) < 16 or not re.fullmatch(r"[A-Za-z0-9_\-]+", code):
            raise ValueError(
                "That doesn't look like an Epic authorizationCode. Copy just the "
                "value between the quotes (no quotes, no commas, no spaces)."
            )
        try:
            client = EpicClient(auth_code=code, cache_dir=default_epic_cache_dir())
            client.login()
        except EpicCorrectiveActionError as e:
            raise ValueError(
                "Epic needs you to accept its privacy policy. In the Epic sign-in "
                "window, accept the privacy policy / complete the prompt, then refresh "
                "the page and paste a fresh authorizationCode here."
            ) from e
        except EpicAuthError as e:
            msg = str(e)
            if "OAuth 400" in msg or "invalid_grant" in msg or "expired" in msg.lower():
                raise ValueError(
                    "That authorizationCode is invalid or already used. Open in browser, "
                    "refresh the page so a new code appears, then paste it here."
                ) from e
            raise ValueError(f"Epic rejected this code: {msg}") from e
    mark_connected(provider, cleaned)
    return {"ok": True, "status": "connected"}


def open_manual_signin(provider: str) -> dict[str, str]:
    """Open the provider settings page in the user's default browser (not Playwright)."""
    from shared.frozen_env import open_url_in_system_browser

    spec = spec_for(provider)
    if spec.kind != "manual":
        raise ValueError(f"{provider} does not use manual sign-in")
    url = spec.login_url
    if not url:
        raise ValueError(f"{provider} has no sign-in URL configured")
    open_url_in_system_browser(url)
    return {"ok": True, "url": url}


def is_local_provider_disabled(provider: str) -> bool:
    """True when the user hid a local-only source (e.g. Amazon Games launcher)."""
    try:
        spec = spec_for(provider)
    except KeyError:
        return False
    if spec.kind != "local":
        return False
    return bool(get_provider_blob(provider).get("disabled"))


def enable_local(provider: str) -> None:
    """Re-enable auto-detection for a local provider after Disconnect (or on Connect)."""
    spec = spec_for(provider)
    if spec.kind != "local":
        raise ValueError(f"{provider} is not a local provider")
    if provider == "ea":
        from clients.ea_client import EaAuthError, EaCaptureError
        from clients.ea_session import extract_ea_desktop_token, juno_account_key

        # Pin the profile before the blocking memory scan so a mid-scan switch
        # cannot write the token into a different profile's secrets.
        profile_id = get_active_profile_id()
        with _with_profile_secrets(profile_id):
            before = connection_generation(get_provider_blob("ea"))
            try:
                token, _diag = extract_ea_desktop_token()
            except (EaAuthError, EaCaptureError) as exc:
                raise ValueError(str(exc)) from exc
            account = juno_account_key(token) or ""

            def _connect(blob: dict[str, Any]) -> dict[str, Any] | None:
                if connection_generation(blob) != before:
                    return None
                blob.pop("disabled", None)
                if account:
                    blob["EA_JUNO_SUB"] = account
                else:
                    blob.pop("EA_JUNO_SUB", None)
                _apply_connected(
                    blob, {"EA_BEARER_TOKEN": token, "enabled": "1"}, clear_error=True
                )
                blob["connection_generation"] = uuid.uuid4().hex
                return blob

            if update_provider_blob("ea", _connect) is None:
                raise ValueError("EA App connection changed while connecting. Try Connect again.")
            _clear_probe_strike("ea", profile_id)
        return

    def _enable(blob: dict[str, Any]) -> dict[str, Any]:
        blob.pop("disabled", None)
        if provider == "itch_local":
            blob["enabled"] = True
        return blob

    update_provider_blob(provider, _enable)


def clear_browser_session(provider: str) -> None:
    """Wipe the persistent browser profile (cookies) and any cached session
    artifacts for a provider, leaving its stored credential blob untouched.

    Used by ``disconnect`` (after the blob is deleted) and by a fresh
    ``Reconnect`` so a stale or expired sign-in never carries over into the
    new sign-in window. For browser-session providers (gog, xbox_wishlist,
    etc.) the profile cookies *are* the credential, so reusing them on
    reconnect is exactly what made "Reconnect" feel like a no-op.
    """
    prof = profile_dir(provider)
    try:
        from auth.cdp_browser import release_chromium_profile_lock

        release_chromium_profile_lock(prof)
    except Exception:  # noqa: BLE001
        pass
    if provider == "ea":
        try:
            from clients.ea_session import ea_connect_snapshot_path

            ea_connect_snapshot_path().unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
    if prof.exists():
        shutil.rmtree(prof, ignore_errors=True)
    if provider == "epic":
        session = epic_cache_dir() / "session.json"
        if session.exists():
            session.unlink(missing_ok=True)
        delete_provider_blob("epic_session")


def disconnect(provider: str) -> None:
    spec = spec_for(provider)
    if spec.kind == "local":

        def _disable(blob: dict[str, Any]) -> dict[str, Any]:
            blob["disabled"] = True
            if provider in ("itch_local", "ea"):
                blob.pop("enabled", None)
            if provider == "ea":
                blob["connection_generation"] = uuid.uuid4().hex
                blob.pop("EA_BEARER_TOKEN", None)
                blob.pop("EA_JUNO_SUB", None)
                blob.pop("status", None)
                blob.pop("last_error", None)
                blob.pop("expired_at", None)
            return blob

        update_provider_blob(provider, _disable)
        if provider == "ea":
            clear_browser_session("ea")
        return
    if spec.kind in ("browser", "oauth"):
        from auth.cdp_browser import release_chromium_profile_lock

        release_chromium_profile_lock(profile_dir(provider))
    delete_provider_blob(provider)
    clear_browser_session(provider)


# Cloudflare-gated Epic flows where wiping the profile on reconnect forces a
# new cf_clearance challenge every time.
PRESERVE_PROFILE_ON_RECONNECT = frozenset({"epic", "epic_wishlist"})


def _should_clear_on_reconnect(provider: str) -> bool:
    return provider not in PRESERVE_PROFILE_ON_RECONNECT


def _unfinished_session_for(provider: str) -> AuthSession | None:
    with _sessions_lock:
        for session in _active_sessions.values():
            if session.provider == provider and not session._finished.is_set():
                return session
    return None


def cancel_browser_auth(provider: str) -> bool:
    """Cancel an in-flight headed sign-in. Returns True when a session was found."""
    existing = _unfinished_session_for(provider)
    if existing is None:
        return False
    existing.cancel()
    existing.finish()
    return True


def _session_is_stale(session: AuthSession) -> bool:
    """True when the session was cancelled or has outlived the connect timeout."""
    if session.is_cancelled():
        return True
    age = time.time() - float(getattr(session, "started_at", 0.0) or 0.0)
    return age > (SUCCESS_WAIT_SEC + 30)


def start_browser_auth(provider: str, *, fresh: bool = False) -> str:
    spec = spec_for(provider)
    if spec.kind == "manual":
        raise ValueError(f"{provider} uses manual sign-in — click Open in browser and paste your API key")
    if spec.kind not in ("browser", "oauth"):
        raise ValueError(f"{provider} does not support browser sign-in")
    existing = _unfinished_session_for(provider)
    if existing is not None:
        if fresh or _session_is_stale(existing):
            # Reconnect, Cancel, or a stuck session past the connect timeout:
            # finish the old gate so the user can retry without waiting.
            existing.cancel()
            existing.finish()
        else:
            raise ValueError(
                f"A sign-in window for {spec.label} is already open. "
                "Finish or close it before starting again."
            )
    # Decide whether to wipe the profile, but do the wipe on the auth worker
    # thread (below). Synchronous clear_browser_session on the HTTP /start
    # thread blocks the stdlib server during WMI/profile lock release and
    # was a documented aggravator for "Server unreachable" during Connect.
    clear_profile = False
    if fresh and _should_clear_on_reconnect(provider):
        # Reconnect: drop the old profile cookies so the sign-in window starts
        # logged out instead of resurrecting the stale/expired session.
        clear_profile = True
    elif provider == "battlenet":
        # Stale jar + broad API traffic caused false Connect before login.
        # Always start Battle.net Connect from a clean profile.
        clear_profile = True
    elif provider in PRESERVE_PROFILE_ON_RECONNECT:
        # Keep profile on reconnect (connected/expired) but drop ghost cookies
        # when starting from disconnected so connect cannot auto-complete on a
        # stale storefront session left in the profile dir.
        if _provider_state(provider) == "disconnected":
            clear_profile = True
    session_id = uuid.uuid4().hex
    session = AuthSession(session_id, provider, fresh_connect=fresh)
    with _sessions_lock:
        _active_sessions[session_id] = session

    def _worker() -> None:
        try:
            if clear_profile:
                session.emit(
                    "status",
                    {"message": "Clearing old browser session…"},
                )
                clear_browser_session(provider)
                if session.is_cancelled():
                    return

            # Prefetch managed Chrome for Testing before the Connect window opens so
            # progress can stream over SSE (wishlist/headless paths still ensure in
            # launch_persistent_profile).
            from auth.cdp_browser import ensure_chromium_executable

            last_emit = [0.0]

            def _on_chromium_progress(done: int, total: int | None) -> None:
                now = time.time()
                if done and total and done < total and (now - last_emit[0]) < 0.4:
                    return
                last_emit[0] = now
                if total and total > 0:
                    pct = min(100, int(100 * done / total))
                    msg = f"Downloading BAKLOG browser… {pct}% (~150 MB one-time)"
                else:
                    mb = max(1, done // (1024 * 1024)) if done else 0
                    msg = f"Downloading BAKLOG browser… {mb} MB (~150 MB one-time)"
                session.emit(
                    "status",
                    {"message": msg, "bytes": done, "total": total},
                )

            ensure_chromium_executable(on_progress=_on_chromium_progress)
            if session.is_cancelled():
                # Cancel during the one-time download: never open the sign-in window.
                return

            creds = run_browser_auth(provider, session)
            if session.is_cancelled():
                # Cancel raced a successful extract: never persist credentials.
                return
            if not creds:
                # Window closed without a completed sign-in. Reset to a clean,
                # current state so the chip never keeps a stale error from a
                # prior run.
                msg = "Sign-in cancelled or timed out before completing."
                mark_invalid(provider, error=msg)
                session.emit("error", {"message": msg})
                return

            from auth.session_probe import (
                ADVISORY_BROWSER_PROBE,
                probe_browser_session,
            )

            if provider in ADVISORY_BROWSER_PROBE:
                # Headed sign-in already confirmed the session via the live page
                # (the connect window won't close until xbox.com reports
                # isSignedIn). The headless re-check is both unreliable AND
                # harmful here: it holds the profile's --user-data-dir lock for
                # up to ~50s, so an immediate WL Xbox run collides and Chrome
                # exits with "profile in use" (code 21). Trust the headed
                # sign-in and do NOT launch a competing background browser.
                with session.commit() as live:
                    if not live:
                        return
                    mark_connected(provider, creds)
                session.emit("extracted", {"status": "connected"})
                return

            probe_err = probe_browser_session(provider, creds)
            with session.commit() as live:
                if not live:
                    return
                if probe_err:
                    mark_invalid(provider, error=probe_err)
                else:
                    mark_connected(provider, creds)
            if probe_err:
                session.emit("error", {"message": probe_err})
            else:
                session.emit("extracted", {"status": "connected"})
        except Exception as exc:  # noqa: BLE001
            # Unexpected failure: clear stale state with a current message.
            with session.commit() as live:
                if not live:
                    return
                mark_invalid(provider, error=f"Sign-in did not complete: {exc}")
            session.emit("error", {"message": str(exc)})
        finally:
            session.finish()
            with _sessions_lock:
                _active_sessions.pop(session_id, None)

    ctx = contextvars.copy_context()
    threading.Thread(
        target=lambda: ctx.run(_worker),
        daemon=True,
        name=f"auth-{provider}",
    ).start()
    return session_id


def get_auth_session(session_id: str) -> AuthSession | None:
    with _sessions_lock:
        return _active_sessions.get(session_id)


def subscribe_auth_events(session_id: str, callback: Callable[[str, dict], None]) -> AuthSession | None:
    session = get_auth_session(session_id)
    if session:
        session.add_listener(callback)
    return session


def set_master_password(password: str | None) -> None:
    from auth.secrets import set_master_password_override

    set_master_password_override(password)