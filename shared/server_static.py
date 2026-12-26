"""Static URL classification and filesystem containment (audit 2026-06-09)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import unquote

from shared.profile_paths import PROFILE_CACHE_JSON_FILES

LIBRARY_JSON_RE = re.compile(r"^/games_[a-z0-9_]+\.json$", re.I)


def _decoded_static_segments(path_only: str, *, casefold: bool) -> list[str]:
    clean = path_only.split("?", 1)[0]
    try:
        decoded = unquote(clean, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        decoded = clean
    segments: list[str] = []
    for seg in decoded.replace("\\", "/").split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if segments:
                segments.pop()
            continue
        segments.append(seg.casefold() if casefold else seg)
    return segments


def normalize_static_path(path_only: str) -> str:
    """Canonical URL path for static classification (decode + casefold segments)."""
    segments = _decoded_static_segments(path_only, casefold=True)
    return "/" + "/".join(segments) if segments else "/"


def static_relpath_preserve_case(path_only: str) -> str:
    """Relative disk path for public static files. Strips . and ..; does not casefold.

    Classification must keep using normalize_static_path so Windows cannot bypass
    denylists with /Profiles. Hashed dist JS from esbuild keeps mixed-case names
    (app-LEFEOLTR.js); casefolding that leaf 404s on Linux.
    """
    return "/".join(_decoded_static_segments(path_only, casefold=False))


def static_class(path_only: str, *, admin_enabled: bool | None = None) -> str:
    """Classify a non-API path: public | data | deny."""
    clean = normalize_static_path(path_only)
    parts = [p for p in clean.split("/") if p]
    if parts and parts[-1] == "tracker.html":
        return "deny"
    if parts and parts[0] == "admin":
        if admin_enabled is None:
            admin_enabled = os.environ.get("BAKLOG_ADMIN") == "1"
        if not admin_enabled:
            return "deny"
        return "public"
    if any(p.startswith(".") for p in parts):
        return "deny"
    if parts and parts[0] == "profiles":
        return "deny"
    if parts and parts[0] == "data":
        return "deny"
    if len(parts) >= 2 and parts[0] == "cache":
        if parts[1] == "auth":
            return "deny"
        if parts[1] in PROFILE_CACHE_JSON_FILES:
            return "data"
        return "deny"
    if LIBRARY_JSON_RE.match(clean) or clean.lower() in (
        "/itad_prices.json",
        "/free_claims.json",
        "/sponsors.json",
    ):
        return "data"
    return "public"


def library_catalog_for_request(filename: str) -> Path | None:
    """Resolve a requested catalog only within the active profile directory."""
    from shared.profile_paths import catalog_path, profile_root

    if not LIBRARY_JSON_RE.fullmatch("/" + filename):
        return None
    try:
        root = os.path.realpath(profile_root())
        candidate = os.path.realpath(catalog_path(filename))
    except (OSError, ValueError):
        return None
    prefix = root if root.endswith(os.sep) else root + os.sep
    if candidate.startswith(prefix):
        return Path(candidate)
    return None


def profile_catalog_path_allowed(path: Path) -> bool:
    """Whether a catalog resolves inside the active profile directory."""
    from shared.profile_paths import profile_root

    try:
        root = Path(os.path.realpath(profile_root()))
        candidate = Path(os.path.realpath(path))
    except (OSError, ValueError):
        return False
    return candidate != root and root in candidate.parents


def resolved_static_path_allowed(resolved: str) -> bool:
    """False when a resolved filesystem path must not be served as static content."""
    try:
        real = Path(resolved).resolve()
    except OSError:
        return False
    if ".profile_static_blocked" in real.parts:
        return False
    from shared.install_paths import bundle_root
    from shared.profile_paths import ROOT as profile_data_root

    rel_posix: str | None = None
    for root in (profile_data_root.resolve(), bundle_root().resolve()):
        try:
            rel_posix = real.relative_to(root).as_posix()
            break
        except ValueError:
            continue
    if rel_posix is None:
        return False
    # Classify sensitive on-disk paths directly. Do NOT reuse static_class on the
    # filesystem-relative path: on disk, profiles/<id>/games_*.json is normal layout
    # while static_class denies URL paths starting with /profiles/.
    parts = [p.casefold() for p in rel_posix.split("/") if p and p != "."]
    if not parts:
        return True
    if parts[-1] in (".env", "tracker.html"):
        return False
    if any(p.startswith(".") for p in parts):
        return False
    if "data" in parts:
        return False
    for i in range(len(parts) - 1):
        if parts[i] == "cache" and parts[i + 1] == "auth":
            return False
    return True
