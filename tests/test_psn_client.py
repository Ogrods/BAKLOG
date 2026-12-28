"""Tests for PSN library playtime aggregation (PS4 + PS5 cross-gen sum)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from clients.psn_client import PsnClient, _accumulate_stat_into_agg, _apply_stat_to_entry, _new_stat_agg


def _stat(
    *,
    title_id: str,
    name: str,
    hours: int = 0,
    minutes: int = 0,
    play_count: int | None = None,
    last: datetime | None = None,
    first: datetime | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        title_id=title_id,
        name=name,
        play_duration=timedelta(hours=hours, minutes=minutes) if hours or minutes else None,
        play_count=play_count,
        last_played_date_time=last,
        first_played_date_time=first,
        image_url=None,
    )


def _trophy_set(*, bronze=0, silver=0, gold=0, platinum=0) -> SimpleNamespace:
    return SimpleNamespace(
        bronze=bronze,
        silver=silver,
        gold=gold,
        platinum=platinum,
    )


def _trophy(
    *,
    comm_id: str = "NPWR22022_00",
    name: str = "Fortnite",
    title_id: str = "PPSA01922_00",
    platform: str = "PS5",
    earned: SimpleNamespace | None = None,
    defined: SimpleNamespace | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        np_communication_id=comm_id,
        title_name=name,
        np_title_id=title_id,
        title_platform=[SimpleNamespace(value=platform)],
        title_icon_url=None,
        progress=10,
        last_updated_datetime=datetime(2024, 2, 17, 20, 21, 43),
        earned_trophies=earned,
        defined_trophies=defined,
    )


class _FakePsnMe:
    def __init__(
        self,
        stats: list,
        trophies: list,
        entitlements: list | None = None,
    ) -> None:
        self._stats = stats
        self._trophies = trophies
        self._entitlements = entitlements or []

    def title_stats(self, limit=None):
        yield from self._stats

    def trophy_titles(self, limit=None):
        yield from self._trophies

    def game_entitlements(self, limit=None):
        yield from self._entitlements


def test_parallel_collect_walks_run_concurrently() -> None:
    """title_stats, trophy_titles, and entitlements walks start in parallel."""
    import threading
    import time

    lock = threading.Lock()
    active: set[str] = set()
    peak = 0

    def track(name: str):
        with lock:
            active.add(name)
            nonlocal peak
            peak = max(peak, len(active))
        time.sleep(0.05)
        with lock:
            active.discard(name)

    class _SlowMe:
        def title_stats(self, limit=None):
            track("stats")
            yield from [_stat(title_id="T1", name="Game A")]

        def trophy_titles(self, limit=None):
            track("trophy")
            yield from [_trophy()]

        def game_entitlements(self, limit=None):
            track("ent")
            yield from []

    client = object.__new__(PsnClient)
    client._client = _SlowMe()
    client.last_dedupe_dropped = 0
    client.last_filtered_non_games = 0
    games = client.collect_library()
    assert peak >= 2
    assert len(games) >= 1


def test_cross_gen_playtime_summed() -> None:
    ps4_min = int(timedelta(hours=2304, minutes=16).total_seconds() // 60)
    ps5_min = int(timedelta(hours=168).total_seconds() // 60)
    stats = [
        _stat(title_id="CUSA07022_00", name="Fortnite", hours=2304, minutes=16),
        _stat(title_id="PPSA01922_00", name="Fortnite", hours=168),
    ]
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(stats, [_trophy(title_id="PPSA01922_00")])
    games = client.collect_library()
    fn = next(g for g in games if g.name == "Fortnite")
    assert fn.playtime_minutes == ps4_min + ps5_min


def test_cross_gen_last_first_play_count_merged() -> None:
    stats = [
        _stat(
            title_id="CUSA07022_00",
            name="Fortnite",
            hours=100,
            play_count=50,
            last=datetime(2024, 6, 1, tzinfo=UTC),
            first=datetime(2018, 1, 1, tzinfo=UTC),
        ),
        _stat(
            title_id="PPSA01922_00",
            name="Fortnite",
            hours=10,
            play_count=5,
            last=datetime(2025, 1, 1, tzinfo=UTC),
            first=datetime(2020, 1, 1, tzinfo=UTC),
        ),
    ]
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(stats, [_trophy()])
    fn = next(g for g in client.collect_library() if g.name == "Fortnite")
    assert fn.play_count == 55
    assert fn.last_played.startswith("2025-01-01")
    assert fn.first_played.startswith("2018-01-01")


def test_single_platform_not_inflated() -> None:
    stats = [_stat(title_id="CUSA12345_00", name="Solo Game", hours=42)]
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(
        stats,
        [_trophy(comm_id="NPWR1", name="Solo Game", title_id="CUSA12345_00")],
    )
    solo = next(g for g in client.collect_library() if g.name == "Solo Game")
    assert solo.playtime_minutes == 42 * 60


def test_edition_suffix_groups_via_dedupe_key() -> None:
    stat_agg = _new_stat_agg()
    _accumulate_stat_into_agg(
        stat_agg,
        _stat(title_id="A", name="Game Name - Deluxe Edition", hours=10),
    )
    _accumulate_stat_into_agg(
        stat_agg,
        _stat(title_id="B", name="Game Name", hours=5),
    )
    from clients.psn_client import PsnGameEntry

    entry = PsnGameEntry(
        id="x",
        np_communication_id="x",
        title_id="A",
        concept_id=None,
        name="Game Name",
        image_url=None,
        platforms=["PS5"],
        trophy_progress=None,
        trophies_earned=None,
        trophies_total=None,
        has_platinum=False,
        platinum_earned=False,
        playtime_minutes=0,
        last_played=None,
        first_played=None,
        play_count=None,
        store_url=None,
    )
    _apply_stat_to_entry(entry, _stat(title_id="A", name="Game Name", hours=5), stat_agg)
    assert entry.playtime_minutes == 15 * 60


def test_trophy_counts_and_platinum_flags() -> None:
    earned = _trophy_set(bronze=10, silver=4, gold=2, platinum=1)
    defined = _trophy_set(bronze=20, silver=8, gold=4, platinum=1)
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(
        [],
        [
            _trophy(
                comm_id="NPWR99999_00",
                name="Platinum Game",
                earned=earned,
                defined=defined,
            )
        ],
    )
    game = next(g for g in client.collect_library() if g.name == "Platinum Game")
    assert game.trophies_earned == 17
    assert game.trophies_total == 33
    assert game.has_platinum is True
    assert game.platinum_earned is True


def test_entitlement_beta_and_non_game_skipped() -> None:
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(
        [],
        [],
        entitlements=[
            {
                "isGame": False,
                "titleMeta": {"titleId": "CUSA00001_00", "name": "Not A Game"},
            },
            {
                "isBeta": True,
                "titleMeta": {"titleId": "CUSA00002_00", "name": "Beta Build"},
            },
            {
                "titleMeta": {
                    "titleId": "CUSA00003_00",
                    "name": "Real Game",
                    "imageUrl": "https://example.com/title.jpg",
                },
                "conceptMeta": {"conceptId": "123", "name": "Real Game"},
                "gameMeta": {"name": "Real Game", "iconUrl": "https://example.com/icon.jpg"},
            },
        ],
    )
    games = client.collect_library()
    names = {g.name for g in games}
    assert "Not A Game" not in names
    assert "Beta Build" not in names
    assert "Real Game" in names
    real = next(g for g in games if g.name == "Real Game")
    assert real.plus is None
    assert real.locked is None


def _plus_entitlement(*, title_id: str, name: str, active: bool, concept_id: str = "99") -> dict:
    return {
        "activeFlag": active,
        "rewardMeta": {"retentionPolicy": 2, "rewardServiceType": 1},
        "titleMeta": {"titleId": title_id, "name": name, "imageUrl": "https://example.com/plus.jpg"},
        "conceptMeta": {"conceptId": concept_id, "name": name},
        "gameMeta": {"name": name, "iconUrl": "https://example.com/plus-icon.jpg"},
    }


def _owned_entitlement(*, title_id: str, name: str, active: bool = True, concept_id: str = "99") -> dict:
    return {
        "activeFlag": active,
        "rewardMeta": {"retentionPolicy": 0, "rewardServiceType": 0},
        "titleMeta": {"titleId": title_id, "name": name, "imageUrl": "https://example.com/owned.jpg"},
        "conceptMeta": {"conceptId": concept_id, "name": name},
        "gameMeta": {"name": name, "iconUrl": "https://example.com/owned-icon.jpg"},
    }


def test_plus_flags_overlay_trophy_rows() -> None:
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(
        [],
        [_trophy(comm_id="NPWRPLUS", name="Plus Game", title_id="PPSA11111_00")],
        entitlements=[_plus_entitlement(title_id="PPSA11111_00", name="Plus Game", active=True)],
    )
    game = next(g for g in client.collect_library() if g.name == "Plus Game")
    assert game.plus is True
    assert game.locked is False


def test_inactive_plus_entitlement_is_locked() -> None:
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(
        [],
        [_trophy(comm_id="NPWRLOCK", name="Locked Game", title_id="CUSA22222_00")],
        entitlements=[_plus_entitlement(title_id="CUSA22222_00", name="Locked Game", active=False)],
    )
    game = next(g for g in client.collect_library() if g.name == "Locked Game")
    assert game.plus is True
    assert game.locked is True


def test_purchase_wins_over_plus_entitlement() -> None:
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(
        [],
        [_trophy(comm_id="NPWROWN", name="Owned Game", title_id="PPSA33333_00")],
        entitlements=[
            _plus_entitlement(title_id="PPSA33333_00", name="Owned Game", active=True),
            _owned_entitlement(title_id="PPSA33333_00", name="Owned Game"),
        ],
    )
    game = next(g for g in client.collect_library() if g.name == "Owned Game")
    assert game.plus is False
    assert game.locked is False


def test_trophy_only_row_has_no_license_flags() -> None:
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(
        [],
        [_trophy(comm_id="NPWRONLY", name="Trophy Only", title_id="CUSA44444_00")],
        entitlements=[],
    )
    game = next(g for g in client.collect_library() if g.name == "Trophy Only")
    assert game.plus is None
    assert game.locked is None


def test_cross_gen_license_merge_owned_beats_plus() -> None:
    client = object.__new__(PsnClient)
    client._client = _FakePsnMe(
        [],
        [
            _trophy(comm_id="NPWRPS5", name="Merge Game", title_id="PPSA55555_00", platform="PS5"),
            _trophy(comm_id="NPWRPS4", name="Merge Game", title_id="CUSA55555_00", platform="PS4"),
        ],
        entitlements=[
            _plus_entitlement(title_id="PPSA55555_00", name="Merge Game", active=False, concept_id="555"),
            _owned_entitlement(title_id="CUSA55555_00", name="Merge Game", concept_id="555"),
        ],
    )
    games = [g for g in client.collect_library() if g.name == "Merge Game"]
    assert len(games) == 1
    assert games[0].plus is False
    assert games[0].locked is False
