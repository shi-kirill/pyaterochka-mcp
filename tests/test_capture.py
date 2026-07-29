from __future__ import annotations

from pyaterochka_mcp.capture import update_config_from_request
from pyaterochka_mcp.config import Config


def test_capture_extracts_session_store_and_coordinates():
    config = Config()
    changed = update_config_from_request(
        config,
        url="https://5d.5ka.ru/api/orders/v8/orders/",
        method="POST",
        headers={
            "x-authorization": "secret-auth",
            "x-session-id": "secret-session",
            "cookie": "sid=secret-cookie",
        },
        json_body={
            "address": {"lat": 55.7, "lon": 37.6, "street": "private"},
            "sap_code": "STORE_CODE",
        },
    )
    assert changed is True
    assert config.store_id == "STORE_CODE"
    assert config.location.lat == 55.7
    assert config.location.lon == 37.6
    assert config.headers["x-authorization"] == "secret-auth"
    assert config.cookies["sid"] == "secret-cookie"


def test_capture_ignores_unrelated_hosts():
    config = Config()
    changed = update_config_from_request(
        config,
        url="https://example.com/api/orders",
        method="GET",
        headers={"x-authorization": "must-not-be-stored"},
    )
    assert changed is False
    assert config.headers == {}
