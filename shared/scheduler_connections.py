"""Per-profile connection checks for unattended background refreshes."""

from __future__ import annotations

from contextlib import nullcontext


def profile_fetcher_connected(key: str, profile_id: str) -> bool:
    """True when this profile has a stored connection usable by the fetcher."""
    from fetchers.registry import AUTH_PROVIDER_BY_KEY

    primary = AUTH_PROVIDER_BY_KEY.get(key)
    if not primary:
        return True

    from auth import manager
    from auth.registry import PROVIDERS
    from shared.platform_support import platform_supported
    from shared.profile_paths import epic_cache_dir, get_active_profile_id

    providers = [primary]
    for provider, spec in PROVIDERS.items():
        if key in spec.fetcher_keys and provider not in providers:
            providers.append(provider)

    ctx = (
        nullcontext()
        if profile_id == get_active_profile_id()
        else manager._with_profile_secrets(profile_id)
    )
    with ctx:
        for provider in providers:
            spec = PROVIDERS[provider]
            blob = manager.get_provider_blob(provider)
            if not platform_supported(spec.platforms) or blob.get("disabled"):
                continue
            if spec.kind == "local":
                if manager._provider_state(provider) == "connected":
                    return True
                continue
            status = blob.get("status")
            if status == "connected":
                return True
            # Expired sessions may retry after the scheduler's auth cooldown.
            if status == "expired":
                return True
            if status in ("disconnected", "disabled"):
                continue
            # Legacy stored credentials predate the explicit status field.
            if any(
                isinstance(blob.get(k), str) and blob[k].strip()
                for k in spec.env_keys
            ):
                return True
            if provider == "epic":
                session = manager.get_provider_blob("epic_session")
                if session.get("refresh_token"):
                    return True
                if epic_cache_dir(profile_id=profile_id).joinpath("session.json").is_file():
                    return True
    return False
