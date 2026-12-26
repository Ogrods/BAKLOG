from fetchers import fetch_epic, fetch_gog
from shared.library_noise import maybe_tag_library_noise_row


def test_gog_non_game_media_keeps_noise_tag():
    row = fetch_gog._build_game_row(
        {"id": 12, "title": "The Quiet Valley", "mediaType": 2}, None, None
    )
    assert "noise" in row["tags"]
    assert maybe_tag_library_noise_row(row, "gog")
    assert "noise" in row["tags"]


def test_epic_excluded_category_keeps_noise_tag():
    row = fetch_epic._build_game_row(
        "cat",
        "ns",
        {"title": "The Quiet Valley", "categories": [{"path": "software"}]},
        None,
    )
    assert "noise" in row["tags"]
    assert maybe_tag_library_noise_row(row, "epic")
    assert "noise" in row["tags"]


def test_obsolete_title_noise_tag_is_still_removed():
    row = {"store": "gog", "name": "The Quiet Valley", "tags": ["noise", "favorite"]}
    assert not maybe_tag_library_noise_row(row, "gog")
    assert row["tags"] == ["favorite"]
