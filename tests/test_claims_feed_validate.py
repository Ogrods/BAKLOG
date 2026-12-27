"""Free-claims feed validation and publishing gates."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from shared.claims_feed_validate import (
    ClaimsValidationError,
    main,
    unexplained_title_changes,
    validate_feed,
    validate_files,
    validate_scrape,
)


def claim(key="a", **extra):
    return {
        "id": key,
        "store": "steam",
        "title": f"Game {key}",
        "claim_url": f"https://example.com/{key}",
        "source": "itad",
        "first_seen": "2026-12-20T10:00:00Z",
        "ends_at": "2027-01-03T10:00:00Z",
        **extra,
    }


def feed(*items):
    return {"generated_at": "2026-12-27T10:00:00Z", "items": list(items)}


def write(root: Path, doc: dict):
    for rel in ("web/free-claims.json", "curated/free_claims.fallback.json"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc), encoding="utf-8")


def test_accepts_additions_removals_and_source_expiry_changes():
    before = feed(claim("a"), claim("b"))
    after = feed(claim("a", ends_at="2027-01-05T10:00:00Z"), claim("c"))
    assert validate_feed(after, fallback=copy.deepcopy(after), check_fallback=True, before=before) == []
    assert unexplained_title_changes(before, after) == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"first_seen": "2026-12-27T10:00:00Z"}, "first_seen moved later"),
        ({"first_seen": None}, "first_seen was removed"),
        ({"title": "World of Warships Ishizucki"}, "Ishizucki"),
        ({"store": ""}, "missing or invalid store"),
        ({"ends_at": "tomorrow"}, "ends_at is not a valid date"),
        ({"claim_url": "javascript:alert(1)"}, "invalid claim link"),
    ],
)
def test_rejects_invalid_or_regressed_claim(change, message):
    errors = validate_feed(feed(claim(**change)), before=feed(claim()))
    assert any(message in error and error.startswith("a:") for error in errors), errors


def test_fractional_seconds_are_equivalent():
    before = feed(claim(first_seen="2026-12-20T10:00:00.500Z"))
    assert validate_feed(feed(claim()), before=before) == []


def test_rejects_duplicates_and_mismatched_files(tmp_path):
    assert any("duplicate id" in e for e in validate_feed(feed(claim(), claim())))
    write(tmp_path, feed(claim()))
    (tmp_path / "curated/free_claims.fallback.json").write_text(
        json.dumps(feed(claim("b"))), encoding="utf-8"
    )
    with pytest.raises(ClaimsValidationError, match="differ"):
        validate_files(tmp_path / "web/free-claims.json", tmp_path / "curated/free_claims.fallback.json")


def test_owner_overrides_and_title_changes():
    before = feed(claim())
    after = feed(claim(title="Corrected"))
    approved = {"field_overrides": {"a": {"title": "Corrected"}}}
    assert unexplained_title_changes(before, after) == ["a"]
    assert unexplained_title_changes(before, after, approved) == []
    assert validate_feed(after, before=before, approved=approved) == []
    errors = validate_feed(before, approved=approved)
    assert any("a: title does not match" in e for e in errors)
    corrected = feed(claim(title="Ishizuchi"))
    assert unexplained_title_changes(feed(claim(title="Ishizucki")), corrected) == []


def test_cli_fails_closed_without_baseline(tmp_path, capsys):
    write(tmp_path, feed(claim()))
    assert main(["--root", str(tmp_path), "--base-ref", "origin/main"]) == 1
    assert "cannot read baseline" in capsys.readouterr().err
    before = tmp_path / "before.json"
    before.write_text(json.dumps(feed(claim())), encoding="utf-8")
    assert main(["--root", str(tmp_path), "--before", str(before)]) == 0


def test_scrape_validation():
    before = feed(claim())
    assert validate_scrape(feed(claim(first_seen="2026-12-27T00:00:00Z")), before)
    assert validate_scrape(feed(claim()), before) == []


def test_pre_push_maps_feed_changes_to_validation_tests():
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "claims_pre_push_related_tests", root / "scripts" / "hooks" / "pre_push_related_tests.py"
    )
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    _, pytest_targets, vitest = hook.plan(["web/free-claims.json"], root)
    assert "tests/test_claims_feed_validate.py" in pytest_targets
    assert "tests/coderabbit-scores-0937.test.js" in vitest

def test_title_spelling_check_ignores_source_descriptions():
    row = claim(
        title="World of Warships Ishizuchi",
        blurb="World of Warships Ishizucki",
        claim_url="https://example.com/Ishizucki",
    )
    assert validate_feed(feed(row)) == []
