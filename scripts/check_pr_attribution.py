"""Reject automated tool attribution in a pull request's commits and current metadata."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

_TOOLS = r"(?:cursor|g[r]ok|x\.ai|cursoragent@)"

# Remove decorative prefixes (Markdown lists, quotes, headings, emphasis, emoji,
# HTML comments/tags) so that only the attribution statement itself is matched.
_PREFIX = re.compile(
    r"^(?:\s+|<!--|-->|<[^>]+>|#{1,6}\s+|>+|[-+]\s+|\d+[.)]\s+|"
    r"[*_`~]+|\[[ xX]\]\s+|[^\w\s<\[(]+)+"
)

_COAUTHOR = re.compile(r"^co-authored-by\s*:\s*(.*)$", re.IGNORECASE)
_MADE_WITH = re.compile(r"^made-with\s*:\s*(.*)$", re.IGNORECASE)
_GENERATED = re.compile(
    r"^(?:(?:this|the)\s+(?:pr|pull request|commit|change|code|patch)\s+"
    r"(?:was|is|has been)\s+)?"
    r"(?:made|generated|created|written|authored|assisted|built)"
    r"(?:\s+|\s*-\s*)(?:with|by)\b\s*:?\s*(.*)$",
    re.IGNORECASE,
)
_BARE_AGENT = re.compile(r"^<?cursoragent@[^\s>]+>?$", re.IGNORECASE)


def _strip_prefix(line: str) -> str:
    text = line.strip()
    # A Markdown link can itself be the start of an attribution line only rarely;
    # preserve links inside the attribution target.
    previous = None
    while text != previous:
        previous = text
        text = _PREFIX.sub("", text, count=1).strip()
    return text


def is_attribution(line: str) -> bool:
    text = _strip_prefix(line)
    if text.startswith("[") and not text.startswith("[["):
        text = _strip_prefix(text[1:])
    if _BARE_AGENT.match(text):
        return True
    for pattern in (_COAUTHOR, _MADE_WITH, _GENERATED):
        match = pattern.match(text)
        if match and re.search(_TOOLS, match.group(1), re.IGNORECASE):
            return True
    return False


def attribution_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if is_attribution(line)]


def fetch_pr(repo: str, number: str, token: str) -> dict:
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    request = urllib.request.Request(
        f"{api}/repos/{repo}/pulls/{number}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "baklog-ci",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    if not isinstance(data, dict) or not isinstance(data.get("title"), str):
        raise ValueError("GitHub returned an invalid pull request")
    if data.get("body") is not None and not isinstance(data.get("body"), str):
        raise ValueError("GitHub returned an invalid pull request description")
    return data


def read_commits(repo: Path) -> list[tuple[str, str]]:
    # pull_request checkouts are merge commits: first parent is the base,
    # second parent is the PR head.
    proc = subprocess.run(
        ["git", "log", "-z", "--format=%H%x00%B", "HEAD^1..HEAD^2", "--"],
        cwd=repo,
        capture_output=True,
        check=True,
    )
    output = proc.stdout.decode("utf-8", errors="replace")
    if not output:
        return []
    parts = output.split("\0")
    if parts and parts[-1] == "":
        parts.pop()
    if len(parts) % 2:
        raise ValueError("Unexpected git log output")
    return [(parts[i].strip(), parts[i + 1]) for i in range(0, len(parts), 2)]


def _is_pr_edit() -> bool:
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        return False
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path:
        return False
    event = json.loads(Path(path).read_text(encoding="utf-8"))
    return isinstance(event, dict) and event.get("action") == "edited"


def main() -> int:
    try:
        repo = os.environ["GITHUB_REPOSITORY"]
        number = os.environ["PR_NUMBER"]
        token = os.environ["GH_TOKEN"]
        try:
            commits = read_commits(Path.cwd())
        except subprocess.CalledProcessError:
            # The PR may have been merged after the edit event was created.
            if _is_pr_edit():
                pr = fetch_pr(repo, number, token)
                if pr.get("merged") is True:
                    print("Skipping attribution check for an edit to a merged pull request.")
                    return 0
            raise
        pr = fetch_pr(repo, number, token)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        detail = ""
        if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
            detail = ": " + exc.stderr.decode("utf-8", errors="replace").strip()
        print(f"::error::Could not read pull request commits or metadata: {exc}{detail}")
        return 1

    failed = False
    bad_commits = [
        f"{sha[:7]} {line}"
        for sha, message in commits
        for line in attribution_lines(message)
    ]
    if bad_commits:
        print("::error::PR commits contain automated tool attribution trailers:")
        print("\n".join(bad_commits))
        failed = True

    bad_pr = attribution_lines(pr["title"] + "\n" + (pr.get("body") or ""))
    if bad_pr:
        print("::error::PR title or description contains automated tool attribution:")
        print("\n".join(bad_pr))
        failed = True

    if not failed:
        print("No automated tool attribution found.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
