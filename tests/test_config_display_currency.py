from types import SimpleNamespace

import server
from shared import wishlist_fx


def test_config_exposes_backend_display_currency(tmp_path, monkeypatch):
    monkeypatch.setattr(wishlist_fx, "itad_path", lambda **_: tmp_path / "missing-itad.json")
    monkeypatch.setenv("ITAD_COUNTRY", "GB")
    monkeypatch.setattr("shared.entitlement.maybe_refresh_local_license", lambda *a, **k: None)
    sent = {}
    monkeypatch.setattr(server, "_send_json", lambda _h, status, body: sent.update(status=status, body=body))

    server.Handler._handle_config_get(SimpleNamespace(headers={}))

    assert sent["status"] == 200
    assert sent["body"]["display_currency"] == "GBP"
