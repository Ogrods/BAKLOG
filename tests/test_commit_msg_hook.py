"""Tests for scripts/hooks/commit-msg, pre-push trailer gate, and repo hygiene."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
COMMIT_MSG_HOOK = REPO_ROOT / "scripts" / "hooks" / "commit-msg"
PRE_PUSH_HOOK = REPO_ROOT / "scripts" / "hooks" / "pre-push"
BANNED_TOKEN = "g" + "rok"


def _find_sh() -> str | None:
    sh = shutil.which("sh")
    if sh:
        return sh
    for candidate in (
        r"C:\Program Files\Git\bin\sh.exe",
        r"C:\Program Files\Git\usr\bin\sh.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def test_hook_scripts_use_lf_line_endings() -> None:
    for hook in (COMMIT_MSG_HOOK, PRE_PUSH_HOOK):
        raw = hook.read_bytes()
        assert b"\r\n" not in raw, f"{hook.name} must use LF line endings for POSIX sh"


def test_no_tracked_file_mentions_banned_tool_name() -> None:
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "grep", "-i", "-l", BANNED_TOKEN],
        capture_output=True,
        text=True,
        check=False,
    )
    hits = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    assert hits == [], f"Tracked files must not mention {BANNED_TOKEN!r}: {hits}"


def test_commit_msg_hook_strips_tool_trailers_and_keeps_humans(tmp_path: Path) -> None:
    sh = _find_sh()
    if not sh:
        pytest.skip("POSIX sh not available")

    msg = tmp_path / "COMMIT_EDITMSG"
    brand = BANNED_TOKEN.capitalize()
    msg.write_text(
        "fix: tighten review score fallback\n\n"
        "Body paragraph stays intact.\n\n"
        f"Co-authored-by: {brand} Build <cursoragent@cursor.com>\n"
        "Co-authored-by: Cursor <cursoragent@cursor.com>\n"
        "Co-authored-by: Bot <helper@x.ai>\n"
        "Co-authored-by: Jane Doe <jane@example.com>\n"
        "Co-authored-by: github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com>\n"
        f"Made-with: {brand}\n"
        "Generated with Cursor\n\n\n",
        encoding="utf-8",
    )

    res = subprocess.run([sh, str(COMMIT_MSG_HOOK), str(msg)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr

    cleaned = msg.read_text(encoding="utf-8")
    assert "cursoragent@cursor.com" not in cleaned
    assert "@x.ai" not in cleaned
    assert BANNED_TOKEN not in cleaned.lower()
    assert "Generated with" not in cleaned
    assert "Co-authored-by: Jane Doe <jane@example.com>" in cleaned
    assert "github-actions[bot]" in cleaned
    assert not cleaned.endswith("\n\n")
