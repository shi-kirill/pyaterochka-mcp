from __future__ import annotations

import json
import stat

import pytest

from pyaterochka_mcp.config import (
    CheckoutSettings,
    Config,
    SavedAddress,
    load_config,
    save_config,
)
from pyaterochka_mcp.errors import PyaterochkaConfigError


def test_config_is_owner_only(monkeypatch, tmp_path):
    monkeypatch.setenv("PYATEROCHKA_MCP_CONFIG_DIR", str(tmp_path))
    config = Config(
        store_id="STORE_CODE",
        transport="chrome",
        cookies={"session": "secret"},
        checkout=CheckoutSettings(preferred_payment_method_id=7),
        saved_addresses={
            "Дом": SavedAddress(
                display="Private address",
                lat=55.7,
                lon=37.6,
                store_id="STORE_CODE",
                details={"flat": "12"},
                courier_comment="Домофон работает",
                picker_comment="Без пакета",
            )
        },
    )
    path = save_config(config)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    loaded = load_config()
    assert loaded.store_id == "STORE_CODE"
    assert loaded.transport == "chrome"
    assert loaded.cookies == {"session": "secret"}
    assert loaded.checkout.preferred_payment_method_id == 7
    assert loaded.saved_addresses["Дом"].store_id == "STORE_CODE"
    assert loaded.saved_addresses["Дом"].details == {"flat": "12"}
    assert loaded.saved_addresses["Дом"].courier_comment == "Домофон работает"
    assert loaded.saved_addresses["Дом"].picker_comment == "Без пакета"
    assert not list(tmp_path.glob(".config.*"))


def test_existing_config_directory_permissions_are_repaired(monkeypatch, tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir(mode=0o755)
    config_dir.chmod(0o755)
    monkeypatch.setenv("PYATEROCHKA_MCP_CONFIG_DIR", str(config_dir))

    save_config(Config(store_id="STORE_CODE"))

    assert stat.S_IMODE(config_dir.stat().st_mode) == 0o700


def test_inline_config_cannot_overwrite_disk_config(monkeypatch, tmp_path):
    monkeypatch.setenv("PYATEROCHKA_MCP_CONFIG_DIR", str(tmp_path))
    disk_config = Config(
        store_id="STORE_CODE",
        cookies={"session": "real-session"},
    )
    path = save_config(disk_config)
    before = path.read_bytes()

    monkeypatch.setenv(
        "PYATEROCHKA_MCP_CONFIG_JSON",
        json.dumps({"store_id": "INLINE"}),
    )
    inline = load_config()
    inline.store_id = "CHANGED"

    assert inline.source == "inline"
    with pytest.raises(PyaterochkaConfigError, match="read-only"):
        save_config(inline)
    assert path.read_bytes() == before


def test_unknown_transport_falls_back_to_http():
    assert Config.from_dict({"transport": "unknown"}).transport == "http"


def test_old_saved_address_without_comments_is_backward_compatible():
    config = Config.from_dict(
        {
            "saved_addresses": {
                "Дом": {
                    "display": "Private address",
                    "lat": 55.7,
                    "lon": 37.6,
                    "store_id": "STORE_CODE",
                    "details": {"flat": "12"},
                }
            }
        }
    )

    profile = config.saved_addresses["Дом"]
    assert profile.courier_comment == ""
    assert profile.picker_comment == ""
