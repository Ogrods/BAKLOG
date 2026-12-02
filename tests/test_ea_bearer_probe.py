"""EA Juno token probe and freshness checks."""

from __future__ import annotations

import base64
import json
import time

from clients.ea_client import EaAuthError
from clients.ea_session import probe_ea_token


def _fresh_juno_jwt() -> str:
    def _enc(obj: dict) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    hdr = {"alg": "RS256"}
    pay = {
        "azp": "JUNO_PC_CLIENT",
        "exp": int(time.time() + 3600),
        "nexus": {"sco": "openid", "enc": "token"},
    }
    return f"{_enc(hdr)}.{_enc(pay)}.signature"


def test_probe_ea_token_reports_auth_error(monkeypatch) -> None:
    tok = _fresh_juno_jwt()

    class Client:
        def __init__(self, _t: str) -> None:
            pass

        def probe_owned_games(self) -> None:
            raise EaAuthError("EA GraphQL unauthorized (401)")

    monkeypatch.setattr("clients.ea_session.EaClient", Client)
    out = probe_ea_token(tok)
    assert out["ok"] is False
    assert "401" in (out.get("error") or "")