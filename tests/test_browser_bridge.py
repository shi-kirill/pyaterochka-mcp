from __future__ import annotations

import json
import subprocess

import pytest

from pyaterochka_mcp.browser_bridge import (
    BrowserBridgeError,
    ChromeBridge,
    _allowed_url,
    _safe_headers,
)


def test_url_allowlist_accepts_only_5ka_https():
    assert _allowed_url("https://5ka.ru/")
    assert _allowed_url("https://5d.5ka.ru/api/catalog")
    assert not _allowed_url("http://5ka.ru/")
    assert not _allowed_url("https://5ka.ru.attacker.example/api")
    assert not _allowed_url("https://user@5ka.ru/api")


def test_browser_managed_headers_are_removed():
    headers = _safe_headers(
        {
            "User-Agent": "captured",
            "Origin": "https://5ka.ru",
            "Sec-Fetch-Site": "same-site",
            "Cookie": "secret",
            "x-app-version": "1.2.3",
        },
        has_body=True,
    )
    assert headers == {
        "x-app-version": "1.2.3",
        "Content-Type": "application/json",
    }


async def test_bridge_starts_one_fetch_and_polls(monkeypatch):
    calls: list[str] = []
    results = iter(
        [
            "request-id",
            json.dumps({"state": "pending"}),
            json.dumps({"state": "done", "status": 200, "body": '{"ok":true}'}),
            "ok",
        ]
    )

    def fake_execute(script: str) -> str:
        calls.append(script)
        return next(results)

    monkeypatch.setattr(
        "pyaterochka_mcp.browser_bridge._execute_javascript", fake_execute
    )
    monkeypatch.setattr("pyaterochka_mcp.browser_bridge.time.sleep", lambda _: None)

    response = await ChromeBridge(timeout=1).request(
        "GET",
        "https://5d.5ka.ru/api/catalog",
        params={"q": "молоко"},
        headers={"x-app-version": "1.2.3"},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert len([script for script in calls if "fetch(" in script]) == 1
    assert "x-app-version" in calls[0]
    assert "%D0%BC%D0%BE%D0%BB%D0%BE%D0%BA%D0%BE" in calls[0]
    assert '"redirect": "error"' in calls[0]
    assert "getReader()" in calls[0]
    assert "reader.cancel()" in calls[0]


def test_no_5ka_tab_has_actionable_error(monkeypatch):
    def fail(*_args, **_kwargs):
        raise subprocess.CalledProcessError(
            1, ["osascript"], stderr="PYATEROCHKA_NO_5KA_TAB"
        )

    monkeypatch.setattr("pyaterochka_mcp.browser_bridge.subprocess.run", fail)
    with pytest.raises(BrowserBridgeError, match="Open https://5ka.ru/"):
        from pyaterochka_mcp.browser_bridge import _execute_javascript

        _execute_javascript("document.title")
