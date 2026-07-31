"""Owner-only local configuration for the unofficial Pyaterochka client."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .errors import PyaterochkaConfigError

DEFAULT_BASE_URLS = {
    "catalog": "https://5d.5ka.ru/api",
    "orders": "https://5d.5ka.ru/api/orders",
    "site": "https://5ka.ru",
}

SESSION_HEADER_NAMES = (
    "authorization",
    "x-authorization",
    "x-session-id",
    "x-tenant-id",
    "x-capabilities",
    "x-attributes",
    "x-attributes-package",
    "x-app-version",
    "x-device-id",
    "x-platform",
    "x-user-segments",
)


def config_dir() -> Path:
    override = os.environ.get("PYATEROCHKA_MCP_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return root / "pyaterochka-mcp"


def config_path() -> Path:
    return config_dir() / "config.json"


@dataclass
class Location:
    lat: float | None = None
    lon: float | None = None
    label: str | None = None

    def is_set(self) -> bool:
        return self.lat is not None and self.lon is not None

    def to_dict(self) -> dict[str, Any]:
        return {"lat": self.lat, "lon": self.lon, "label": self.label}

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> Location:
        value = value or {}
        return cls(lat=value.get("lat"), lon=value.get("lon"), label=value.get("label"))


@dataclass
class SavedAddress:
    """Owner-only delivery profile stored in the local 0600 config file."""

    display: str
    lat: float
    lon: float
    store_id: str
    details: dict[str, str] = field(default_factory=dict)
    courier_comment: str = ""
    picker_comment: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "display": self.display,
            "lat": self.lat,
            "lon": self.lon,
            "store_id": self.store_id,
            "details": self.details,
            "courier_comment": self.courier_comment,
            "picker_comment": self.picker_comment,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> SavedAddress:
        return cls(
            display=str(value.get("display") or ""),
            lat=float(value["lat"]),
            lon=float(value["lon"]),
            store_id=str(value.get("store_id") or ""),
            details={
                str(key): str(item)
                for key, item in (value.get("details") or {}).items()
                if item is not None
            },
            courier_comment=str(value.get("courier_comment") or ""),
            picker_comment=str(value.get("picker_comment") or ""),
        )


@dataclass
class CheckoutSettings:
    submit_enabled: bool = False
    max_total: float = 10_000.0
    preview_ttl_seconds: int = 180
    preferred_payment_method_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "submit_enabled": self.submit_enabled,
            "max_total": self.max_total,
            "preview_ttl_seconds": self.preview_ttl_seconds,
            "preferred_payment_method_id": self.preferred_payment_method_id,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> CheckoutSettings:
        value = value or {}
        return cls(
            submit_enabled=bool(value.get("submit_enabled", False)),
            max_total=float(value.get("max_total", 10_000.0)),
            preview_ttl_seconds=int(value.get("preview_ttl_seconds", 180)),
            preferred_payment_method_id=(
                int(value["preferred_payment_method_id"])
                if value.get("preferred_payment_method_id") is not None
                else None
            ),
        )


@dataclass
class Config:
    store_id: str | None = None
    mode: str = "delivery"
    transport: str = "http"
    base_urls: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_BASE_URLS))
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    location: Location = field(default_factory=Location)
    saved_addresses: dict[str, SavedAddress] = field(default_factory=dict)
    endpoints: dict[str, dict[str, Any]] = field(default_factory=dict)
    checkout: CheckoutSettings = field(default_factory=CheckoutSettings)
    source: Literal["file", "inline"] = field(default="file", repr=False, compare=False)

    def has_browser_session(self) -> bool:
        lowered = {key.lower() for key in self.headers}
        return bool(self.cookies) or any(
            name in lowered for name in SESSION_HEADER_NAMES
        )

    def configured_private_endpoints(self) -> list[str]:
        return sorted(self.endpoints)

    def to_dict(self) -> dict[str, Any]:
        return {
            "store_id": self.store_id,
            "mode": self.mode,
            "transport": self.transport,
            "base_urls": self.base_urls,
            "headers": self.headers,
            "cookies": self.cookies,
            "location": self.location.to_dict(),
            "saved_addresses": {
                name: address.to_dict()
                for name, address in self.saved_addresses.items()
            },
            "endpoints": self.endpoints,
            "checkout": self.checkout.to_dict(),
        }

    @classmethod
    def from_dict(
        cls,
        value: dict[str, Any] | None,
        *,
        source: Literal["file", "inline"] = "file",
    ) -> Config:
        value = value or {}
        base_urls = dict(DEFAULT_BASE_URLS)
        base_urls.update(value.get("base_urls") or {})
        transport = str(value.get("transport") or "http").lower()
        if transport not in {"http", "chrome"}:
            transport = "http"
        return cls(
            store_id=value.get("store_id"),
            mode=str(value.get("mode") or "delivery"),
            transport=transport,
            base_urls=base_urls,
            headers={str(k): str(v) for k, v in (value.get("headers") or {}).items()},
            cookies={str(k): str(v) for k, v in (value.get("cookies") or {}).items()},
            location=Location.from_dict(value.get("location")),
            saved_addresses={
                str(name): SavedAddress.from_dict(address)
                for name, address in (value.get("saved_addresses") or {}).items()
                if isinstance(address, dict)
            },
            endpoints=dict(value.get("endpoints") or {}),
            checkout=CheckoutSettings.from_dict(value.get("checkout")),
            source=source,
        )


def load_config() -> Config:
    inline = os.environ.get("PYATEROCHKA_MCP_CONFIG_JSON")
    if inline:
        return Config.from_dict(json.loads(inline), source="inline")
    path = config_path()
    if not path.exists():
        return Config()
    return Config.from_dict(json.loads(path.read_text(encoding="utf-8")))


def save_config(config: Config) -> Path:
    if config.source == "inline":
        raise PyaterochkaConfigError(
            "PYATEROCHKA_MCP_CONFIG_JSON is read-only. Remove it and use the "
            "owner-only config file before changing local settings."
        )
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".config.",
            delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            os.chmod(temporary_path, 0o600)
            json.dump(config.to_dict(), stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise
    os.chmod(path, 0o600)
    return path
