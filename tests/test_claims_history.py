"""Regression tests for preserving free-claims history across the pipeline."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import fetchers.build_free_claims as bfc
import fetchers.fetch_claim_sources as fcs
from shared import claims_paths
from shared.claims_history import load_history


def write(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "repo"
    root.mkdir()
    private = tmp_path / "private" / "claims"
    private.mkdir(parents=True)
    monkeypatch.chdir(root)
    monkeypatch.setenv(claims_paths.INTERNAL_REPO_ENV, str(private.parent))
    now = datetime.now(UTC).replace(microsecond=0)

    def stamp(days: float = 0) -> str:
        return (now + timedelta(days=days)).isoformat().replace("+00:00", "Z")

    def claim(key: str, **extra) -> dict:
        return {
            "id": key,
            "store": "steam",
            "title": f"Game {key}",
            "claim_url": f"https://example.com/{key}",
            "source": "itad",
            **extra,
        }

    monkeypatch.setattr(bfc, "INPUT_PATH", Path("free-claims.input.json"))
    monkeypatch.setattr(bfc, "AUTO_PATH", Path("curated/free_claims.auto.json"))
    monkeypatch.setattr(bfc, "APPROVED_PATH", Path("curated/free_claims.approved.json"))
    monkeypatch.setattr(bfc, "OUTPUT_PATH", Path("web/free-claims.json"))
    monkeypatch.setattr(bfc, "FALLBACK_PATH", Path("curated/free_claims.fallback.json"))
    monkeypatch.setattr(bfc, "free_claims_path", lambda: root / "profile.json")
    monkeypatch.setattr(fcs, "OUTPUT_PATH", Path("curated/free_claims.auto.json"))
    monkeypatch.setattr(
        bfc,
        "_enrich_item",
        lambda raw, last_call, cover_lookup=None, **kwargs: dict(raw),
    )
    write(root / "free-claims.input.json", {"items": []})

    class Env:
        pass

    e = Env()
    e.root = root
    e.local = root / "curated/free_claims.auto.json"
    e.private = private / "free_claims.auto.json"
    e.approved = private / "free_claims.approved.json"
    e.web = root / "web/free-claims.json"
    e.fallback = root / "curated/free_claims.fallback.json"
    e.stamp = stamp
    e.claim = claim
    e.remote = None
    monkeypatch.setattr(bfc, "load_origin_main_feed", lambda _root: e.remote)

    def build(*args):
        monkeypatch.setattr(sys, "argv", ["build_free_claims.py", "--no-profile", *args])
        return bfc.main()

    def fetch(items, *args):
        monkeypatch.setattr(
            fcs, "collect_claims", lambda sources, **kw: ([dict(i) for i in items], {"itad": len(items)})
        )
        monkeypatch.setattr(sys, "argv", ["fetch_claim_sources.py", *args])
        return fcs.main()

    e.build = build
    e.fetch = fetch
    return e


@pytest.mark.parametrize("local_state", ["stale", "missing", "corrupt"])
def test_fetch_uses_newer_private_scrape(env, local_state):
    e = env
    old = e.claim("a", first_seen=e.stamp(-3), header_image="https://example.com/a.jpg")
    write(e.private, {"fetched_at": e.stamp(-1), "sources": {"itad": 1}, "items": [old]})
    if local_state == "stale":
        write(e.local, {"fetched_at": e.stamp(-5), "items": [e.claim("b", first_seen=e.stamp(-5))]})
    elif local_state == "corrupt":
        e.local.parent.mkdir(parents=True, exist_ok=True)
        e.local.write_text("{broken", encoding="utf-8")

    assert e.fetch([e.claim("a")]) == 0
    row = read(e.local)["items"][0]
    assert row["first_seen"] == old["first_seen"]
    assert row["header_image"] == old["header_image"]


def test_custom_fetch_output_is_isolated(env):
    e = env
    write(e.private, {"fetched_at": e.stamp(-1), "items": [e.claim("a", first_seen=e.stamp(-3))]})
    custom = e.root / "custom.json"
    assert e.fetch([e.claim("a")], "--output", str(custom)) == 0
    assert read(custom)["items"][0]["first_seen"] != e.stamp(-3)
    assert not e.local.exists()


def test_fetch_stops_when_all_history_is_unreadable(env):
    e = env
    e.local.parent.mkdir(parents=True, exist_ok=True)
    e.local.write_text("{broken", encoding="utf-8")
    e.private.write_text("[]", encoding="utf-8")
    assert e.fetch([e.claim("a")]) == 1
    assert e.local.read_text(encoding="utf-8") == "{broken"
    assert e.private.read_text(encoding="utf-8") == "[]"


def test_corrupt_history_reports_warning(env):
    e = env
    e.local.parent.mkdir(parents=True, exist_ok=True)
    e.local.write_text("{broken", encoding="utf-8")
    write(e.private, {"fetched_at": e.stamp(-1), "items": [e.claim("a", first_seen=e.stamp(-3))]})
    history, _, warnings = load_history(e.root, e.local, include_git=False)
    assert history["a"]["first_seen"] == e.stamp(-3)
    assert warnings


def test_build_restores_history_and_seeds_newer_scrape(env):
    e = env
    original = e.stamp(-4)
    write(e.local, {"fetched_at": e.stamp(-2), "items": [e.claim("a", first_seen=e.stamp(-2))]})
    write(e.private, {"fetched_at": e.stamp(-1), "items": [
        e.claim("a", first_seen=e.stamp(-2)),
        e.claim("private-only", first_seen=e.stamp(-1)),
    ]})
    e.remote = {"generated_at": e.stamp(-1), "items": [e.claim("a", first_seen=original)]}
    write(e.approved, {"ids": ["a"]})

    assert e.build() == 0
    built = {r["id"]: r for r in read(e.web)["items"]}
    assert built["a"]["first_seen"] == original
    local = {r["id"]: r for r in read(e.local)["items"]}
    assert "private-only" in local
    assert local["a"]["first_seen"] == original
    assert read(e.web) == read(e.fallback)


@pytest.mark.parametrize("override", [None, "Owner corrected title"])
def test_build_carries_newest_main_title_and_overrides(env, override):
    e = env
    carried = e.claim(
        "carried",
        title="World of Warships Ishizucki",
        first_seen=e.stamp(-3),
        ends_at=e.stamp(5),
    )
    write(e.web, {"generated_at": e.stamp(-2), "items": [carried]})
    write(e.fallback, {"generated_at": e.stamp(-2), "items": [carried]})
    remote_title = "Remote corrected title" if override is None else "Remote title"
    e.remote = {
        "generated_at": e.stamp(-1),
        "items": [{**carried, "title": remote_title}],
    }
    write(e.local, {"fetched_at": e.stamp(-1), "items": [e.claim("current", first_seen=e.stamp(-1))]})
    approved = {"ids": ["current", "carried"]}
    if override:
        approved["field_overrides"] = {"carried": {"title": override}}
    write(e.approved, approved)

    assert e.build() == 0
    built = {r["id"]: r for r in read(e.web)["items"]}
    assert built["carried"]["title"] == (override or remote_title)


def test_build_corrects_known_misspelling_without_override(env):
    e = env
    carried = e.claim(
        "carried",
        title="World of Warships Ishizucki",
        first_seen=e.stamp(-3),
        ends_at=e.stamp(5),
    )
    write(e.web, {"generated_at": e.stamp(-1), "items": [carried]})
    write(e.local, {"fetched_at": e.stamp(-1), "items": [e.claim("current", first_seen=e.stamp(-1))]})
    write(e.approved, {"ids": ["current", "carried"]})
    assert e.build() == 0
    built = {r["id"]: r for r in read(e.web)["items"]}
    assert built["carried"]["title"] == "World of Warships Ishizuchi"


def test_interrupted_enrichment_does_not_change_approvals_or_feeds(env, monkeypatch):
    e = env
    expired = e.claim("expired", first_seen=e.stamp(-30), ends_at=e.stamp(-10))
    current = e.claim("current", first_seen=e.stamp(-1))
    write(e.local, {"fetched_at": e.stamp(-1), "items": [expired, current]})
    write(e.approved, {"ids": ["expired", "current"]})
    write(e.web, {"generated_at": e.stamp(-1), "items": [current]})
    write(e.fallback, {"generated_at": e.stamp(-1), "items": [current]})
    before = {p: p.read_bytes() for p in (e.approved, e.web, e.fallback, e.local)}

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(bfc, "_enrich_item", interrupt)
    with pytest.raises(KeyboardInterrupt):
        e.build()
    assert {p: p.read_bytes() for p in before} == before

    monkeypatch.setattr(
        bfc, "_enrich_item", lambda raw, last_call, cover_lookup=None, **kwargs: dict(raw)
    )
    assert e.build() == 0
    assert "expired" not in read(e.approved)["ids"]


def test_invalid_build_does_not_overwrite_outputs(env, monkeypatch):
    e = env
    current = e.claim("current", first_seen=e.stamp(-1))
    write(e.local, {"fetched_at": e.stamp(-1), "items": [current]})
    monkeypatch.setattr(
        bfc,
        "_enrich_item",
        lambda raw, last_call, cover_lookup=None, **kwargs: {**raw, "claim_url": "ftp://example.com/x"},
    )
    write(e.approved, {"ids": ["current"]})
    write(e.web, {"generated_at": e.stamp(-1), "items": [current]})
    write(e.fallback, {"generated_at": e.stamp(-1), "items": [current]})
    before = {p: p.read_bytes() for p in (e.web, e.fallback, e.approved, e.local)}
    assert e.build() == 1
    assert {p: p.read_bytes() for p in before} == before


def test_sync_preserves_private_first_seen_and_enrichment(env):
    from shared.claims_sync import _share_newer_local_scrape

    e = env
    write(e.private, {"fetched_at": e.stamp(-2), "items": [
        e.claim("a", first_seen=e.stamp(-4), header_image="https://example.com/a.jpg")
    ]})
    write(e.local, {"fetched_at": e.stamp(-1), "items": [e.claim("a", first_seen=e.stamp(-1))]})
    assert _share_newer_local_scrape(e.root, e.private.parent.parent)
    row = read(e.private)["items"][0]
    assert row["first_seen"] == e.stamp(-4)
    assert row["header_image"] == "https://example.com/a.jpg"

def test_seed_local_scrape_preserves_local_history(env):
    e = env
    write(e.local, {"fetched_at": e.stamp(-2), "items": [
        e.claim("a", first_seen=e.stamp(-4), header_image="https://example.com/a.jpg"),
        e.claim("removed", first_seen=e.stamp(-4)),
    ]})
    write(e.private, {"fetched_at": e.stamp(-1), "items": [
        e.claim("a", title="Newer title", first_seen=e.stamp(-1)),
    ]})
    assert bfc._seed_local_scrape(e.root, e.local, e.private)
    rows = read(e.local)["items"]
    assert [r["id"] for r in rows] == ["a"]
    assert rows[0]["title"] == "Newer title"
    assert rows[0]["first_seen"] == e.stamp(-4)
    assert rows[0]["header_image"] == "https://example.com/a.jpg"


def test_carried_claim_keeps_older_published_enrichment(env):
    e = env
    old = e.claim(
        "carried", first_seen=e.stamp(-3), ends_at=e.stamp(5),
        header_image="https://example.com/cover.jpg", review_percent=90,
    )
    write(e.web, {"generated_at": e.stamp(-2), "items": [old]})
    newest = {k: v for k, v in old.items() if k not in ("header_image", "review_percent")}
    newest["title"] = "Newest title"
    e.remote = {"generated_at": e.stamp(-1), "items": [newest]}
    write(e.local, {"fetched_at": e.stamp(-1), "items": []})
    write(e.approved, {"ids": ["carried"]})
    assert e.build() == 0
    for path in (e.web, e.fallback):
        row = read(path)["items"][0]
        assert row["title"] == "Newest title"
        assert row["header_image"] == old["header_image"]
        assert row["review_percent"] == 90


def test_manual_claim_without_source_passes_publish_validation(env):
    from shared.claims_feed_validate import load_manual_ids, validate_files

    e = env
    manual = e.claim("a", title="Manual title", first_seen=e.stamp(-1), ends_at=e.stamp(5))
    manual.pop("source")
    write(e.root / "free-claims.input.json", {"items": [manual]})
    write(e.local, {"fetched_at": e.stamp(-1), "items": []})
    approved = {"ids": [], "field_overrides": {"a": {"title": "Auto override"}}}
    write(e.approved, approved)
    assert e.build() == 0
    doc = validate_files(
        e.web, e.fallback, approved=approved,
        manual_ids=load_manual_ids(e.root, approved),
    )
    assert doc["items"][0]["title"] == "Manual title"


def test_owner_edit_during_final_write_is_preserved(env, monkeypatch):
    e = env
    expired = e.claim("expired", first_seen=e.stamp(-30), ends_at=e.stamp(-10))
    current = e.claim("current", first_seen=e.stamp(-1))
    write(e.local, {"fetched_at": e.stamp(-1), "items": [expired, current]})
    write(e.approved, {"ids": ["expired", "current"]})
    original = bfc.safe_write_text
    changed = {"ids": ["expired", "current", "owner-added"]}

    def write_and_edit(path, text, *args, **kwargs):
        result = original(path, text, *args, **kwargs)
        if Path(path).resolve() == e.fallback.resolve():
            write(e.approved, changed)
        return result

    monkeypatch.setattr(bfc, "safe_write_text", write_and_edit)
    assert e.build() == 1
    assert read(e.approved) == changed
