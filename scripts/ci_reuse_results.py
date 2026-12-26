"""Preserve full CI results when a pull request edit only changes its metadata.

Skipped jobs count as successful required checks, so metadata-only runs must
report the result of the latest full run instead of skipping required jobs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

EDIT_MARKER = "Triggered by metadata edit"
FULL_MARKER = "Triggered by full CI event"
FULL_JOB_MARKER = "Full CI execution"
PYTHON_JOB = "Python (ruff + pytest, fast)"
MACOS_JOB = "Python (macOS smoke)"
CHANGES_JOB = "Detect Python changes"
INITIAL_ATTRIBUTION = "Reject automated tool attribution on PR commits and body"
FINAL_ATTRIBUTION = "Recheck current PR attribution"
PYTHON_TESTS = ("Lint with ruff", "Run pytest (excluding slow)")


class Api:
    def __init__(self, repo: str, token: str) -> None:
        self.repo = repo
        self.token = token
        self.base = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")

    def get(self, path: str) -> dict[str, Any]:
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
        if not isinstance(data, dict):
            raise ValueError("GitHub returned an invalid response")
        return data

    def pages(self, path: str, key: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        sep = "&" if "?" in path else "?"
        page = 1
        while True:
            data = self.get(f"{path}{sep}per_page=100&page={page}")
            items = data.get(key)
            if not isinstance(items, list):
                raise ValueError(f"GitHub response has no {key}")
            result.extend(items)
            if len(items) < 100:
                return result
            page += 1

    def jobs(self, run_id: int) -> list[dict[str, Any]]:
        return self.pages(f"actions/runs/{run_id}/jobs?filter=latest", "jobs")


def step_conclusion(job: dict[str, Any], name: str) -> str | None:
    for step in job.get("steps") or []:
        if step.get("name") == name:
            return step.get("conclusion")
    return None


def run_kind(jobs: list[dict[str, Any]]) -> str | None:
    for job in jobs:
        if job.get("name") == "PR attribution":
            if step_conclusion(job, EDIT_MARKER) == "success":
                return "edit"
            if step_conclusion(job, FULL_MARKER) == "success":
                return "full"
    return None


def same_pr(run: dict[str, Any], current: dict[str, Any]) -> bool:
    def numbers(item: dict[str, Any]) -> set[int]:
        return {p["number"] for p in item.get("pull_requests") or [] if "number" in p}

    a, b = numbers(run), numbers(current)
    if a and b:
        return bool(a & b)
    return (
        run.get("head_branch") == current.get("head_branch")
        and (run.get("head_repository") or {}).get("full_name")
        == (current.get("head_repository") or {}).get("full_name")
    )


def evaluate(job_name: str, jobs: list[dict[str, Any]]) -> str:
    """Return success, failure, or full (run this job completely)."""
    job = next((j for j in jobs if j.get("name") == job_name), None)
    if job is None:
        return "full"
    conclusion = job.get("conclusion")
    if conclusion == "success":
        return "success"
    if conclusion == "skipped" and job_name == MACOS_JOB:
        changes = next((j for j in jobs if j.get("name") == CHANGES_JOB), None)
        if changes and changes.get("conclusion") == "success":
            return "success"
        return "full"
    if conclusion == "failure" and job_name == PYTHON_JOB:
        initial = step_conclusion(job, INITIAL_ATTRIBUTION)
        final = step_conclusion(job, FINAL_ATTRIBUTION)
        if initial == "failure":
            # Tests never ran; execute them now that current attribution passed.
            return "full"
        if final == "failure" and all(step_conclusion(job, name) == "success" for name in PYTHON_TESTS):
            return "success"
    if conclusion == "failure":
        return "failure"
    # Cancelled, timed out, or otherwise incomplete: actually run the job.
    return "full"


def find_previous(
    api: Any,
    run_id: int,
    job_name: str,
    *,
    wait_seconds: float = 20 * 60,
    poll_seconds: float = 15,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    current = api.get(f"actions/runs/{run_id}")
    query = urllib.parse.urlencode({"event": "pull_request", "head_sha": current["head_sha"]})
    runs = api.pages(f"actions/workflows/ci.yml/runs?{query}", "workflow_runs")
    candidates = sorted(
        (
            r
            for r in runs
            if r["run_number"] < current["run_number"]
            and r.get("head_sha") == current["head_sha"]
            and same_pr(r, current)
        ),
        key=lambda r: r["run_number"],
        reverse=True,
    )
    deadline = clock() + wait_seconds

    for candidate in candidates:
        while True:
            run = api.get(f"actions/runs/{candidate['id']}")
            jobs = api.jobs(candidate["id"])
            kind = run_kind(jobs)
            job = next((j for j in jobs if j.get("name") == job_name), None)

            if kind == "edit":
                if job and step_conclusion(job, FULL_JOB_MARKER) == "success":
                    if job.get("status") == "completed":
                        return evaluate(job_name, jobs)
                    if run.get("status") == "completed":
                        return "full"
                else:
                    break
            elif kind == "full":
                if job and job.get("status") == "completed":
                    print(f"Previous {job_name}: run {run['id']}, {job.get('conclusion')}")
                    return evaluate(job_name, jobs)
                if run.get("status") == "completed":
                    return evaluate(job_name, jobs)
            elif run.get("status") == "completed":
                # Older workflow versions have no markers. Treat completed runs
                # without markers conservatively as full runs.
                return evaluate(job_name, jobs)

            if clock() >= deadline:
                print("Previous CI result is still pending; running the full job.")
                return "full"
            sleep(poll_seconds)
    return "full"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job", required=True)
    args = parser.parse_args()
    try:
        api = Api(os.environ["GITHUB_REPOSITORY"], os.environ["GH_TOKEN"])
        result = find_previous(api, int(os.environ["GITHUB_RUN_ID"]), args.job)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(f"reuse={'false' if result == 'full' else 'true'}\n")
    except (KeyError, OSError, ValueError) as exc:
        print(f"::error::Could not read previous CI results: {exc}")
        return 1
    if result == "failure":
        print(f"::error::Previous full CI job failed: {args.job}. Rerun the full CI job to clear it.")
        return 1
    print(f"{args.job}: {'run full job' if result == 'full' else 'previous result preserved'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
