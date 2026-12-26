"""Library catalog requests stay within the active profile."""

import json
import os
from http import HTTPStatus

import pytest

import server
from shared import profile_paths, wishlist_fx
from shared.server_static import library_catalog_for_request


@pytest.fixture()
def profiles(tmp_path, monkeypatch):
    root = tmp_path / "profiles"
    for name in ("alpha", "beta"):
        (root / name).mkdir(parents=True)
    monkeypatch.setattr(profile_paths, "ROOT", tmp_path)
    monkeypatch.setattr(profile_paths, "PROFILES_DIR", root)
    monkeypatch.setattr(profile_paths, "INDEX_FILE", root / "index.json")
    profile_paths.INDEX_FILE.write_text(json.dumps({"active": "alpha"}), encoding="utf-8")
    profile_paths.clear_request_profile_id()
    return root


@pytest.fixture()
def responses(monkeypatch):
    sent = []
    monkeypatch.setattr(server, "_send_json", lambda handler, status, body: sent.append((status, body)))
    return sent


class Handler:
    def __init__(self):
        self.errors = []

    def send_error(self, status, message):
        self.errors.append(status)


def test_existing_and_missing_catalogs(profiles, responses):
    (profiles / "alpha" / "games_steam.json").write_text('{"games": []}', encoding="utf-8")
    (profiles / "alpha" / "games_imported_custom.json").write_text('{"games": []}', encoding="utf-8")
    (profiles / "beta" / "games_gog.json").write_text('{"games": []}', encoding="utf-8")
    handler = Handler()

    assert server._maybe_serve_empty_library_json(handler, "/games_steam.json") is False
    assert server._maybe_serve_empty_library_json(handler, "/games_imported_custom.json") is False
    assert server._maybe_serve_empty_library_json(handler, "/games_gog.json") is True
    assert responses == [(HTTPStatus.OK, {"game_count": 0, "games": []})]
    assert handler.errors == []


@pytest.mark.parametrize(
    "filename",
    [
        "../beta/games_steam.json",
        "..\\beta\\games_steam.json",
        "games_steam.json\n",
        "data/personal.json",
        "",
    ],
)
def test_rejects_non_catalog_filenames(profiles, filename):
    assert library_catalog_for_request(filename) is None


def test_rejects_absolute_filename(profiles):
    assert library_catalog_for_request(str(profiles / "beta" / "games_steam.json")) is None


def test_case_variants_follow_filesystem(profiles, responses):
    path = profiles / "alpha" / "games_steam.json"
    path.write_text('{"games": []}', encoding="utf-8")
    requested = profiles / "alpha" / "GAMES_STEAM.JSON"
    expected_exists = requested.is_file()
    served_empty = server._maybe_serve_empty_library_json(Handler(), "/GAMES_STEAM.JSON")
    assert served_empty is (not expected_exists)


@pytest.mark.parametrize("target_dir", ["beta", "alpha-sibling"])
def test_symlink_outside_active_profile_is_rejected(profiles, responses, monkeypatch, target_dir):
    target_root = profiles / target_dir
    target_root.mkdir(exist_ok=True)
    target = target_root / "games_wishlist_psn.json"
    target.write_text('{"games": []}', encoding="utf-8")
    link = profiles / "alpha" / "games_wishlist_psn.json"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are unavailable")

    repaired = []
    monkeypatch.setattr(wishlist_fx, "repair_converted_wishlist_file", repaired.append)
    handler = Handler()
    assert server._maybe_serve_empty_library_json(handler, "/games_wishlist_psn.json") is True
    assert handler.errors == [HTTPStatus.NOT_FOUND]
    assert responses == []
    assert repaired == []


def test_resolved_catalog_outside_profile_is_rejected(profiles, responses, monkeypatch):
    outside = profiles / "beta" / "games_wishlist_psn.json"
    outside.write_text('{"games": []}', encoding="utf-8")
    requested = profiles / "alpha" / "games_wishlist_psn.json"
    realpath = os.path.realpath

    def fake_realpath(path, *args, **kwargs):
        if os.fspath(path) == os.fspath(requested):
            return realpath(outside)
        return realpath(path, *args, **kwargs)

    monkeypatch.setattr(os.path, "realpath", fake_realpath)
    repaired = []
    monkeypatch.setattr(wishlist_fx, "repair_converted_wishlist_file", repaired.append)
    handler = Handler()
    assert server._maybe_serve_empty_library_json(handler, "/games_wishlist_psn.json") is True
    assert handler.errors == [HTTPStatus.NOT_FOUND]
    assert responses == []
    assert repaired == []


def test_linked_profiles_parent_still_serves_catalog(profiles, responses, monkeypatch):
    (profiles / "alpha" / "games_steam.json").write_text('{"games": []}', encoding="utf-8")
    linked = profiles.parent / "linked-profiles"
    try:
        linked.symlink_to(profiles, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are unavailable")
    monkeypatch.setattr(profile_paths, "PROFILES_DIR", linked)
    monkeypatch.setattr(profile_paths, "INDEX_FILE", linked / "index.json")
    assert server._maybe_serve_empty_library_json(Handler(), "/games_steam.json") is False


@pytest.mark.parametrize(
    "filename,request_path",
    [
        ("games_steam.json", "/games_steam.json"),
        ("games_steam.json", "/games%5Fsteam.json"),
        ("games_steam.json", "/./games_steam.json"),
        ("itad_prices.json", "/itad_prices.json"),
    ],
)
@pytest.mark.parametrize("outside", [False, True])
def test_static_catalog_serving_respects_active_profile(
    profiles, monkeypatch, filename, request_path, outside
):
    own = profiles / "alpha" / filename
    own.write_text('{"games": []}', encoding="utf-8")
    other = profiles / "beta" / filename
    other.write_text('{"games": []}', encoding="utf-8")
    monkeypatch.setattr("shared.install_paths.bundle_root", lambda: profiles.parent)
    if outside:
        realpath = os.path.realpath

        def fake_realpath(path, *args, **kwargs):
            if os.fspath(path) == os.fspath(own):
                return realpath(other)
            return realpath(path, *args, **kwargs)

        monkeypatch.setattr(os.path, "realpath", fake_realpath)

    handler = server.Handler.__new__(server.Handler)
    result = server.Path(handler.translate_path(request_path))
    if outside:
        assert ".profile_static_blocked" in result.parts
    else:
        assert result == own
