"""EA Desktop (Windows) live Juno token extraction and session helpers."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from .ea_client import EaAuthError, EaCaptureError, EaClient

EA_COOKIE_SESSION = "cookie"  # Kept only so legacy callers/migrations don't ImportError.
EA_DESKTOP_PROCESSES = ("eadesktop.exe", "eabackgroundservice.exe")

# Match standard 3-part base64url JWTs starting with {"... -> eyJ
_JWT_RE = re.compile(
    rb"eyJ[A-Za-z0-9_-]{10,256}\.eyJ[A-Za-z0-9_-]{20,8192}\.[A-Za-z0-9_-]{20,1024}"
)

# Memory scan bounds: skip huge mapped blobs (>64 MB) and overlap chunk reads by more
# than the longest token _JWT_RE accepts (259 + 1 + 8195 + 1 + 1024 = 9480 bytes) so a
# JWT straddling two ReadProcessMemory buffers is never cut in half.
_MAX_REGION_BYTES = 64 * 1024 * 1024
_READ_CHUNK_BYTES = 1024 * 1024
_CHUNK_OVERLAP_BYTES = 10 * 1024


class EaDesktopNotRunningError(EaAuthError):
    """Raised when neither EADesktop.exe nor EABackgroundService.exe is running."""


def ea_connect_snapshot_path() -> Path:
    """Legacy snapshot path retained so auth.manager.clear_browser_session cleans cleanly."""
    from shared.profile_paths import profile_cache_dir

    return profile_cache_dir() / "ea" / "connect_snapshot.json"


def _b64url_json(segment: bytes | str) -> dict[str, Any] | None:
    try:
        raw = segment.encode("ascii") if isinstance(segment, str) else segment
        pad = b"=" * ((4 - (len(raw) % 4)) % 4)
        decoded = base64.urlsafe_b64decode(raw + pad)
        obj = json.loads(decoded.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return obj if isinstance(obj, dict) else None


def decode_juno_jwt(token: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Return (header, payload) if ``token`` is a syntactically valid 3-part JWT."""
    parts = (token or "").strip().split(".")
    if len(parts) != 3:
        return None
    header = _b64url_json(parts[0])
    payload = _b64url_json(parts[1])
    if not header or not payload:
        return None
    return header, payload


def is_valid_juno_access_token(
    token: str,
    *,
    now: float | None = None,
    min_ttl_sec: int = 60,
) -> tuple[bool, float]:
    """Validate that ``token`` is a live RS256 JUNO_PC_CLIENT access JWT (not refresh/HS256).

    Returns ``(is_valid, exp_epoch)``.
    """
    parsed = decode_juno_jwt(token)
    if not parsed:
        return False, 0.0
    header, payload = parsed
    if header.get("alg") != "RS256":
        return False, 0.0
    if payload.get("azp") != "JUNO_PC_CLIENT":
        return False, 0.0
    nexus = payload.get("nexus")
    # Both access and refresh tokens carry `nexus.enc`; only the access token
    # carries scope/client/product claims (`sco` / `cli` / `prd`).
    if not isinstance(nexus, dict) or not nexus.get("sco"):
        return False, 0.0
    exp_raw = payload.get("exp")
    if not isinstance(exp_raw, (int, float)) or not math.isfinite(exp_raw):
        return False, 0.0
    now_ts = time.time() if now is None else now
    if float(exp_raw) <= now_ts + min_ttl_sec:
        return False, float(exp_raw)
    return True, float(exp_raw)


def is_ea_token_fresh(token: str, *, min_ttl_sec: int = 60) -> bool:
    """Fast local JWT expiry/claim check with zero network or process I/O."""
    if not token or token.strip() == EA_COOKIE_SESSION:
        return False
    ok, _ = is_valid_juno_access_token(token.strip(), min_ttl_sec=min_ttl_sec)
    return ok


def juno_account_key(token: str) -> str | None:
    """Stable account identity from a Juno access JWT (for profile rebind checks)."""
    parsed = decode_juno_jwt(token)
    if not parsed:
        return None
    _header, payload = parsed
    for key in ("sub", "pid", "user_id", "uid"):
        val = payload.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    nexus = payload.get("nexus")
    if isinstance(nexus, dict):
        for key in ("uid", "pid", "sub"):
            val = nexus.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
    return None


def ea_desktop_installed() -> bool:
    """Cheap on-disk check for EA Desktop on Windows (<1 ms, safe for status polls)."""
    if sys.platform != "win32":
        return False
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app and (Path(local_app) / "Electronic Arts" / "EA Desktop").is_dir():
        return True
    for env_key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        base = os.environ.get(env_key, "").strip()
        if base and (Path(base) / "Electronic Arts" / "EA Desktop").is_dir():
            return True
    # Fallback default install root when subprocess env scrubs ProgramFiles
    if Path(r"C:\Program Files\Electronic Arts\EA Desktop").is_dir():
        return True
    return False


def _find_ea_pids_win32() -> list[tuple[int, str]]:
    """Return [(pid, exe_name_lower), ...] for running EA Desktop processes, EADesktop.exe first."""
    if sys.platform != "win32":
        return []

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", wt.LONG),
            ("dwFlags", wt.DWORD),
            ("szExeFile", wt.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wt.BOOL
    kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []

    matches: list[tuple[int, str]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        has_row = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while has_row:
            exe = (entry.szExeFile or "").lower()
            if exe in EA_DESKTOP_PROCESSES:
                matches.append((int(entry.th32ProcessID), exe))
            has_row = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)

    # Prefer EADesktop.exe over EABackgroundService.exe when both are running.
    matches.sort(key=lambda pair: (0 if pair[1] == "eadesktop.exe" else 1, pair[0]))
    return matches


def ea_desktop_running() -> bool:
    """True if EADesktop.exe or EABackgroundService.exe is currently running."""
    return bool(_find_ea_pids_win32())


def _scan_chunk_for_tokens(
    chunk: bytes,
    *,
    more_follows: bool,
    now: float,
    seen: set[str],
    found: list[tuple[float, str]],
) -> bytes:
    """Append valid Juno tokens in ``chunk`` to ``found``; return the tail for the next read."""
    if b"eyJ" in chunk:
        for m in _JWT_RE.finditer(chunk):
            # A match touching the buffer end may be cut mid-signature; the returned
            # tail carries it into the next read where it is matched whole.
            if more_follows and m.end() == len(chunk):
                continue
            tok = m.group(0).decode("ascii", errors="ignore")
            if tok in seen:
                continue
            seen.add(tok)
            valid, exp = is_valid_juno_access_token(tok, now=now)
            if valid:
                found.append((exp, tok))
    return chunk[-_CHUNK_OVERLAP_BYTES:] if len(chunk) > _CHUNK_OVERLAP_BYTES else chunk


def _scan_pid_for_juno_tokens(pid: int, *, now: float) -> tuple[list[tuple[float, str]], bool]:
    """Scan readable committed memory of ``pid``.

    Returns ``([(exp, token), ...], opened_process)`` where ``opened_process`` is
    True once ``OpenProcess`` succeeds for ``pid`` (distinguishing an accessible
    process with no token from an elevated/SYSTEM service denied to non-admin users).
    """
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    MEM_COMMIT = 0x1000
    PAGE_NOACCESS = 0x01
    PAGE_GUARD = 0x100
    READABLE_MASK = 0x02 | 0x04 | 0x08 | 0x20 | 0x40 | 0x80  # R, RW, WC, ER, ERW, EWC

    class MEMORY_BASIC_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BaseAddress", ctypes.c_void_p),
            ("AllocationBase", ctypes.c_void_p),
            ("AllocationProtect", wt.DWORD),
            ("PartitionId", wt.WORD),
            ("RegionSize", ctypes.c_size_t),
            ("State", wt.DWORD),
            ("Protect", wt.DWORD),
            ("Type", wt.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.VirtualQueryEx.argtypes = [
        wt.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(MEMORY_BASIC_INFORMATION),
        ctypes.c_size_t,
    ]
    kernel32.VirtualQueryEx.restype = ctypes.c_size_t
    kernel32.ReadProcessMemory.argtypes = [
        wt.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.ReadProcessMemory.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        return [], False

    opened_process = True
    found: list[tuple[float, str]] = []
    seen_tokens: set[str] = set()
    mbi = MEMORY_BASIC_INFORMATION()
    mbi_size = ctypes.sizeof(mbi)
    addr = 0
    max_user_addr = (1 << 47) if ctypes.sizeof(ctypes.c_void_p) == 8 else 0x7FFFFFFF
    buf = ctypes.create_string_buffer(_READ_CHUNK_BYTES)

    try:
        while addr < max_user_addr:
            queried = kernel32.VirtualQueryEx(
                handle, ctypes.c_void_p(addr), ctypes.byref(mbi), mbi_size
            )
            if not queried:
                break
            base = int(mbi.BaseAddress or 0)
            size = int(mbi.RegionSize or 0)
            if size <= 0:
                break
            next_addr = base + size

            protect = int(mbi.Protect)
            is_readable = (
                int(mbi.State) == MEM_COMMIT
                and size <= _MAX_REGION_BYTES
                and not (protect & (PAGE_GUARD | PAGE_NOACCESS))
                and bool(protect & READABLE_MASK)
            )
            if is_readable:
                offset = 0
                tail = b""
                while offset < size:
                    to_read = min(_READ_CHUNK_BYTES, size - offset)
                    bytes_read = ctypes.c_size_t(0)
                    ok = kernel32.ReadProcessMemory(
                        handle,
                        ctypes.c_void_p(base + offset),
                        buf,
                        to_read,
                        ctypes.byref(bytes_read),
                    )
                    n = int(bytes_read.value)
                    if not ok or n <= 0:
                        tail = b""
                        offset += to_read
                        continue
                    tail = _scan_chunk_for_tokens(
                        tail + buf.raw[:n],
                        more_follows=offset + n < size,
                        now=now,
                        seen=seen_tokens,
                        found=found,
                    )
                    offset += n

            if next_addr <= addr:
                break
            addr = next_addr
    finally:
        kernel32.CloseHandle(handle)

    return found, opened_process


def extract_ea_desktop_token() -> tuple[str, dict[str, Any]]:
    """Extract the newest non-expired RS256 JUNO_PC_CLIENT access token from EA Desktop memory.

    Returns ``(token, diagnostics_dict)``.
    Raises :class:`EaDesktopNotRunningError` when EA Desktop is closed or inaccessible, or
    :class:`EaCaptureError` / :class:`EaAuthError` when running without a valid signed-in token.
    """
    if sys.platform != "win32":
        raise EaAuthError("EA Desktop memory token extraction requires Windows.")

    pids = _find_ea_pids_win32()
    diag: dict[str, Any] = {
        "processes_seen": [{"pid": pid, "exe": exe} for pid, exe in pids],
        "opened_any": False,
        "candidates_valid": 0,
    }
    if not pids:
        raise EaDesktopNotRunningError(
            "EA Desktop is not running. Launch the EA App on this PC, sign in, and try again."
        )

    now = time.time()
    opened_any = False
    candidates: list[tuple[float, str, int, str]] = []
    for pid, exe in pids:
        tokens, opened = _scan_pid_for_juno_tokens(pid, now=now)
        if opened:
            opened_any = True
        for exp, tok in tokens:
            candidates.append((exp, tok, pid, exe))

    diag["opened_any"] = opened_any
    diag["candidates_valid"] = len(candidates)
    if not candidates:
        if not opened_any:
            raise EaDesktopNotRunningError(
                "EA Desktop window process is not open or not accessible (only the background "
                "service may be running). Launch the EA App on this PC, sign in, and try again."
            )
        raise EaCaptureError(
            "EA Desktop is running, but no signed-in EA session token was found in memory. "
            "Make sure you are signed in to the EA App (and not stuck on the login screen), "
            "wait a few seconds for your library to load, and retry."
        )

    # Pick the valid token with the furthest expiration timestamp.
    candidates.sort(key=lambda item: item[0], reverse=True)
    best_exp, best_token, best_pid, best_exe = candidates[0]
    diag["selected_pid"] = best_pid
    diag["selected_exe"] = best_exe
    diag["selected_exp"] = int(best_exp)
    diag["ttl_hours"] = round((best_exp - now) / 3600.0, 2)
    return best_token, diag


def probe_ea_token(token: str, cookies: list[dict] | dict | None = None) -> dict[str, Any]:
    """Lightweight GraphQL probe against Juno using the desktop client headers."""
    _ = cookies
    out: dict[str, Any] = {"ok": False, "error": None}
    cleaned = (token or "").strip()
    if not cleaned or cleaned == EA_COOKIE_SESSION:
        out["error"] = "empty or legacy cookie token"
        return out
    if not is_ea_token_fresh(cleaned):
        out["error"] = "EA token is expired or not a JUNO_PC_CLIENT access token"
        return out
    try:
        EaClient(cleaned).probe_owned_games()
        out["ok"] = True
        return out
    except EaAuthError as exc:
        out["error"] = str(exc)
        return out
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
        return out