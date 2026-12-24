"""Tests for Steam review enrichment helpers."""

from __future__ import annotations

import pytest

from shared.steam_match import close_enough_title, normalize_title


@pytest.mark.parametrize(
    ("target", "candidate", "expected"),
    [
        ("death stranding", "death stranding 2 on beach", False),
        ("death stranding", "death stranding director s cut", False),
        ("death stranding", "death stranding digital artbook", False),
        ("death stranding", "death stranding", True),
        ("death stranding 2", "death stranding 2 on beach", True),
        ("control", "control ultimate edition", True),
        ("age of wonders", "age of wonders 4", False),
    ],
)
def test_close_enough_title_sequel_guard(target: str, candidate: str, expected: bool) -> None:
    assert close_enough_title(normalize_title(target), normalize_title(candidate)) is expected


def test_search_appid_retries_cleaned_title(monkeypatch: pytest.MonkeyPatch) -> None:
    from enrichers import enrich_steam_reviews as esr

    calls: list[str] = []

    def fake_search(term: str) -> int | None:
        calls.append(term)
        return 205100 if term == "Dishonored" else None

    monkeypatch.setattr(esr, "steam_search", fake_search)
    assert esr.search_appid("Dishonored - Definitive Edition") == (205100, 2)
    assert calls == ["Dishonored - Definitive Edition", "Dishonored"]


def test_search_appid_skips_retry_for_plain_titles(monkeypatch: pytest.MonkeyPatch) -> None:
    from enrichers import enrich_steam_reviews as esr

    calls: list[str] = []
    monkeypatch.setattr(esr, "steam_search", lambda term: calls.append(term))
    assert esr.search_appid("Hollow Knight") == (None, 1)
    assert calls == ["Hollow Knight"]
