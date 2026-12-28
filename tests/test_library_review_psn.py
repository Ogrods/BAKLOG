from __future__ import annotations

import json
import sys
from unittest.mock import MagicMock

from fetchers import _base, fetch_psn


def test_fingerprint_skip_prunes_only_missing_rows(tmp_path, monkeypatch):
    catalog = tmp_path / "games_psn.json"
    personal = tmp_path / "personal.json"
    rows = [
        {"store": "psn", "id": "1", "name": "A Returned Game"},
        {"store": "psn", "id": "2", "name": "B Missing Game", "stale": True},
        {"store": "psn", "id": "3", "name": "C Other Game"},
    ]
    catalog.write_text(
        json.dumps(
            {
                "games": rows,
                "title_stats_count": 2,
                "max_last_played": None,
                "license_fingerprint": "same-licenses",
            }
        ),
        encoding="utf-8",
    )
    personal.write_text(
        json.dumps({"personal": {_base.DROPPED_IDS_KEY: {"psn": ["1", "2"]}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(_base, "personal_path", lambda: personal)
    monkeypatch.setattr(_base, "resolve_catalog_path", lambda p: catalog)
    monkeypatch.setattr(fetch_psn, "catalog_file", lambda p: catalog)
    monkeypatch.setattr(fetch_psn, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(fetch_psn, "resolve_env", lambda *a, **k: "test-token")
    client = MagicMock()
    client.validate_session.return_value = "tester"
    client.probe_library_fingerprint.return_value = (2, None, "same-licenses")
    monkeypatch.setattr(fetch_psn, "PsnClient", lambda *a, **k: client)
    monkeypatch.setattr(fetch_psn, "HltbClient", MagicMock())
    monkeypatch.setattr(fetch_psn, "run_with_heartbeat", lambda fn, *a, **k: fn())
    monkeypatch.setattr(sys, "argv", ["fetch_psn", "--only-new", "--skip-hltb"])

    assert fetch_psn.main() == 0
    client.collect_library.assert_not_called()
    saved = json.loads(catalog.read_text(encoding="utf-8"))["games"]
    assert [g["id"] for g in saved] == ["1", "3"]
