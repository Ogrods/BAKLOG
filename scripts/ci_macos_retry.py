"""Retry macOS CI only when runner capacity cancelled the current run."""

from __future__ import annotations

import os
import subprocess
import sys
import urllib.parse
from typing import Any

from ci_reuse_results import MACOS_JOB, Api, run_kind, same_pr


def superseded(api: Any, run: dict[str, Any]) -> str | None:
    sha = run["head_sha"]
    event = run.get("event")

    if event == "pull_request":
        prs = run.get("pull_requests") or []
        numbers = [p["number"] for p in prs]
        if not numbers:
            # Fork pull requests may omit the pull_requests array.
            owner = ((run.get("head_repository") or {}).get("owner") or {}).get("login")
            if not owner:
                full = (run.get("head_repository") or {}).get("full_name") or ""
                owner = full.split("/")[0]
            query = urllib.parse.urlencode(
                {"state": "open", "head": f"{owner}:{run.get('head_branch') or ''}", "per_page": 100}
            )
            matches = api.get_list(f"pulls?{query}")
            numbers = [p["number"] for p in matches]
        if not numbers:
            return "pull request is closed or no longer available"
        for number in numbers:
            pr = api.get(f"pulls/{number}")
            if pr.get("state") != "open":
                return f"pull request #{number} is closed"
            if (pr.get("head") or {}).get("sha") != sha:
                return f"pull request #{number} has a newer commit"
    elif event == "push":
        branch = run.get("head_branch") or ""
        ref = api.get(f"branches/{urllib.parse.quote(branch, safe='')}")
        if (ref.get("commit") or {}).get("sha") != sha:
            return f"branch {branch} has a newer commit"

    query = urllib.parse.urlencode({"event": event or "", "per_page": 100})
    if run.get("head_branch"):
        query += "&" + urllib.parse.urlencode({"branch": run["head_branch"]})
    newer = api.get(f"actions/workflows/ci.yml/runs?{query}").get("workflow_runs")
    if not isinstance(newer, list):
        raise ValueError("GitHub response has no workflow_runs")
    for other in newer:
        if other["run_number"] <= run["run_number"]:
            continue
        if event == "pull_request":
            if not same_pr(other, run):
                continue
        elif other.get("head_branch") != run.get("head_branch"):
            continue
        # A metadata-only edit does not replace the full CI run.
        if other.get("head_sha") == sha and run_kind(api.jobs(other["id"])) == "edit":
            continue
        return f"newer CI run {other['id']} exists"
    return None


def retry_reason(api: Any, run_id: int, attempt: int) -> tuple[bool, str]:
    run = api.get(f"actions/runs/{run_id}")
    if run.get("status") != "completed" or run.get("run_attempt") != attempt:
        return False, "run is already active or has another attempt"
    if run.get("conclusion") != "failure":
        return False, f"run conclusion is {run.get('conclusion')}"
    if attempt >= 4:
        return False, "retry limit reached"

    jobs = api.pages(f"actions/runs/{run_id}/attempts/{attempt}/jobs", "jobs")
    unstarted = [
        j for j in jobs
        if j.get("name") == MACOS_JOB
        and j.get("conclusion") == "cancelled"
        and j.get("runner_id") in (0, None)
        and not (j.get("steps") or [])
    ]
    others = [
        j for j in jobs
        if j.get("name") != MACOS_JOB
        and j.get("conclusion") not in ("success", "skipped", "neutral")
    ]
    if len(unstarted) != 1:
        return False, "macOS job was not cancelled before receiving a runner"
    if others:
        names = ", ".join(f"{j.get('name')} ({j.get('conclusion')})" for j in others)
        return False, f"other jobs did not complete successfully: {names}"

    reason = superseded(api, run)
    if reason:
        return False, reason
    return True, "macOS job never received a runner"


class RetryApi(Api):
    def get_list(self, path: str) -> list[dict[str, Any]]:
        import json
        import urllib.request

        request = urllib.request.Request(
            f"{self.base}/repos/{self.repo}/{path}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "baklog-ci",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
        if not isinstance(data, list):
            raise ValueError("GitHub returned an invalid list")
        return data


def main() -> int:
    repo = os.environ["REPO"]
    run_id = int(os.environ["RUN_ID"])
    attempt = int(os.environ["ATTEMPT"])
    api = RetryApi(repo, os.environ["GH_TOKEN"])
    retry, reason = retry_reason(api, run_id, attempt)
    print(reason)
    if not retry:
        print("Nothing to retry.")
        return 0
    subprocess.run(
        ["gh", "run", "rerun", str(run_id), "--failed", "-R", repo],
        check=True,
    )
    print(f"Re-ran attempt {attempt + 1} of run {run_id}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
