"""Regression tests: personal data and removal records across fetcher writes."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from fetchers import _base
from shared import server_personal

KEY = _base.DROPPED_IDS_KEY


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    path = tmp_path / "data" / "personal.json"
    path.parent.mkdir()
    monkeypatch.setattr(_base, "personal_path", lambda: path)
    monkeypatch.setattr(server_personal, "personal_path", lambda: path)
    monkeypatch.setattr(server_personal, "personal_dir", lambda: path.parent)
    monkeypatch.setattr(server_personal, "personal_backup_dir", lambda: path.parent / "backups")
    monkeypatch.setattr(server_personal, "_rebind_after_save", lambda: None)
    path.write_text(
        json.dumps({"personal": {KEY: {"gog": ["1", "2"]}}}),
        encoding="utf-8",
    )
    return {"personal": path, "catalog": tmp_path / "games_gog.json"}


def read(env: dict) -> dict:
    return json.loads(env["personal"].read_text(encoding="utf-8"))["personal"]


def row(i: str, **kw) -> dict:
    return {"id": i, "store": "gog", "name": f"Game {i}", **kw}


def test_concurrent_server_save_survives_fetcher_expiration(env, monkeypatch) -> None:
    entered = threading.Event()
    release = threading.Event()
    real = _base.safe_write_text

    def paused(path, text, *a, **kw):
        if Path(path) == env["personal"] and not entered.is_set():
            entered.set()
            assert release.wait(10)
        return real(path, text, *a, **kw)

    monkeypatch.setattr(_base, "safe_write_text", paused)

    def fetch() -> None:
        out = _base.apply_carry_forward([row("1")], [], key_fn=_base.row_key_by_id)
        _base.write_catalog_text(env["catalog"], json.dumps({"games": out}))

    t = threading.Thread(target=fetch)
    t.start()
    assert entered.wait(10)

    def save() -> None:
        with server_personal._personal_lock:
            doc = server_personal.load_personal_doc()
            doc["personal"]["gog:9"] = {"notes": "concurrent edit"}
            doc["personal"][KEY]["steam"] = ["7"]
            server_personal.save_personal_doc(doc)

    s = threading.Thread(target=save)
    s.start()
    s.join(0.5)
    release.set()
    t.join(10)
    s.join(10)
    assert not t.is_alive() and not s.is_alive()
    personal = read(env)
    assert personal.get("gog:9") == {"notes": "concurrent edit"}
    assert personal[KEY] == {"gog": ["2"], "steam": ["7"]}


@pytest.mark.parametrize("writer", ["text", "games", "guarded"])
def test_expiration_waits_for_successful_catalog_write(env, writer) -> None:
    out = _base.apply_carry_forward([row("1")], [row("1", stale=True)], key_fn=_base.row_key_by_id)
    assert read(env)[KEY] == {"gog": ["1", "2"]}
    if writer == "text":
        _base.write_catalog_text(env["catalog"], json.dumps({"games": out}))
    elif writer == "games":
        _base.write_games_json(env["catalog"], store="gog", games=out)
    else:
        assert _base.write_catalog_guarded(
            env["catalog"], json.dumps({"games": out}), count=out, label="GOG"
        ) == 0
    assert read(env)[KEY] == {"gog": ["2"]}


def test_refused_or_failed_write_keeps_removal_records(env, monkeypatch) -> None:
    env["catalog"].write_text(
        json.dumps({"games": [row(str(i)) for i in range(10)]}), encoding="utf-8"
    )
    out = _base.apply_carry_forward([row("1")], [], key_fn=_base.row_key_by_id)
    assert _base.write_catalog_guarded(
        env["catalog"], json.dumps({"games": out}), count=out, label="GOG"
    ) == 3
    assert read(env)[KEY] == {"gog": ["1", "2"]}

    _base.write_games_json(env["catalog"], store="gog", games=out, dry_run=True)
    assert read(env)[KEY] == {"gog": ["1", "2"]}

    def fail(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(_base, "safe_write_text", fail)
    with pytest.raises(OSError):
        _base.write_catalog_text(env["catalog"], json.dumps({"games": out}))
    assert read(env)[KEY] == {"gog": ["1", "2"]}


def test_stale_browser_save_does_not_restore_expired_removal(env) -> None:
    stale = server_personal.load_personal_doc()
    out = _base.apply_carry_forward([row("1")], [], key_fn=_base.row_key_by_id)
    _base.write_catalog_text(env["catalog"], json.dumps({"games": out}))
    assert read(env)[KEY] == {"gog": ["2"]}

    stale["personal"]["gog:5"] = {"notes": "new note"}
    stale["base_dropped_ids"] = {"gog": ["1", "2"]}
    saved = server_personal.save_personal_doc(stale)
    assert saved["personal"][KEY] == {"gog": ["2"]}
    assert saved["personal"]["gog:5"] == {"notes": "new note"}
