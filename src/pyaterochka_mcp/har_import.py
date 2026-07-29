"""Import session material from a local Chrome/Firefox HAR without printing secrets."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .config import Config, config_dir, load_config, save_config
from .security import redact

ALLOWED_HOST_SUFFIXES = (".5ka.ru",)
SESSION_HEADERS = {
    "accept-language",
    "authorization",
    "origin",
    "referer",
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
    "sec-fetch-dest",
    "sec-fetch-mode",
    "sec-fetch-site",
    "x-app-version",
    "x-attributes",
    "x-attributes-package",
    "x-authorization",
    "x-capabilities",
    "x-device-id",
    "x-platform",
    "x-session-id",
    "x-tenant-id",
    "x-user-segments",
    "user-agent",
    "x-client-version",
}
SECRET_HEADERS = {
    "authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x-authorization",
    "x-session-id",
}
STORE_RE = re.compile(r"/stores/([^/?]+)/")
CART_ITEM_VERSION_RE = re.compile(
    r"^/api/orders/(v\d+)/orders/[^/]+/item(?:/[^/]+)?/?$",
    re.IGNORECASE,
)


def _headers(items: list[dict[str, Any]] | None) -> dict[str, str]:
    return {
        str(item.get("name") or "").lower(): str(item.get("value") or "")
        for item in items or []
        if item.get("name")
    }


def _cookies_from_header(value: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for part in value.split(";"):
        name, separator, cookie_value = part.strip().partition("=")
        if separator and name:
            result[name] = cookie_value
    return result


def _redact(value: Any, *, key: str = "", depth: int = 0) -> Any:
    return redact(value, key=key, depth=depth)


def _shape(value: Any, *, depth: int = 0) -> Any:
    """Describe a captured response without retaining personal or product values."""
    if depth > 8:
        return "<nested>"
    if isinstance(value, dict):
        return {
            str(key): _shape(item, depth=depth + 1)
            for key, item in list(value.items())[:200]
        }
    if isinstance(value, list):
        return {
            "type": "array",
            "sample_item": _shape(value[0], depth=depth + 1) if value else None,
        }
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return "string"


def _parse_post_data(request: dict[str, Any]) -> Any:
    post_data = request.get("postData") or {}
    text = post_data.get("text")
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return "<non-JSON body omitted>"


def _response_shape(entry: dict[str, Any]) -> Any:
    content = (entry.get("response") or {}).get("content") or {}
    text = content.get("text")
    if not text or content.get("encoding") == "base64":
        return None
    try:
        return _shape(json.loads(text))
    except (TypeError, json.JSONDecodeError):
        return None


def _suggest_name(method: str, path: str) -> str | None:
    lowered = path.lower()
    if "/api/ordering/public/v1/orders/reason-to-cancel" in lowered:
        return "cancel_reasons"
    if re.search(r"/api/ordering/public/v1/orders/[^/]+/cancel/?$", lowered):
        return "order_cancel" if method == "POST" else None
    if lowered.endswith("/api/ordering/public/v1/orders/active"):
        return "active_orders"
    if lowered.rstrip("/").endswith("/api/ordering/public/v1/orders"):
        return "order_history" if method == "GET" else None

    if re.search(r"/api/orders/v\d+/orders/checkout-info/[^/]+/?$", lowered):
        return "checkout_info"
    if re.search(r"/api/orders/v3/orders/?$", lowered) and method == "GET":
        return "cart_list"
    if re.search(r"/api/orders/v(?:4|8)/orders/?$", lowered) and method == "POST":
        return "cart_create"
    if re.search(r"/api/orders/v(?:6|10)/orders/[^/]+/?$", lowered) and method == "GET":
        return "cart_get"
    if re.search(r"/api/orders/v(?:5|8)/orders/[^/]+/item/?$", lowered):
        return "cart_add" if method == "POST" else None
    if re.search(r"/api/orders/v(?:5|8)/orders/[^/]+/item/[^/]+/?$", lowered):
        if method == "PUT":
            return "cart_set"
        if method == "DELETE":
            return "cart_delete"
    if (
        re.search(r"/api/orders/v(?:5|8)/orders/[^/]+/items/?$", lowered)
        and method == "DELETE"
    ):
        return "cart_clear"

    if "checkout" in lowered or "summary" in lowered:
        return "checkout_preview"
    if ("cart" in lowered or "basket" in lowered) and method == "GET":
        return "cart_get"
    if "cart" in lowered or "basket" in lowered:
        if any(word in lowered for word in ("clear", "delete", "remove-all")):
            return "cart_clear"
        return "cart_set_or_add"
    if "order" in lowered and any(
        word in lowered for word in ("submit", "create", "place")
    ):
        return "order_submit"
    if "order" in lowered and any(
        word in lowered for word in ("active", "track", "status")
    ):
        return "active_orders"
    return None


def _apply_known_cart_version(config: Config, path: str) -> None:
    """Apply only the captured version, never concrete cart or product ids."""
    match = CART_ITEM_VERSION_RE.fullmatch(path)
    if not match:
        return
    version = match.group(1).lower()
    item_routes = {
        "cart_add": {
            "method": "POST",
            "base": "orders",
            "path": f"/{version}/orders/{{cart_id}}/item/",
        },
        "cart_set": {
            "method": "PUT",
            "base": "orders",
            "path": f"/{version}/orders/{{cart_id}}/item/{{product_id}}/",
            "json": {"qty": "{quantity}"},
        },
        "cart_delete": {
            "method": "DELETE",
            "base": "orders",
            "path": f"/{version}/orders/{{cart_id}}/item/{{product_id}}/",
        },
        "cart_clear": {
            "method": "DELETE",
            "base": "orders",
            "path": f"/{version}/orders/{{cart_id}}/items/",
        },
    }
    config.endpoints.update(item_routes)
    # The current web client rolls these endpoint families together behind one
    # feature flag: v5 item routes use v4/v6/v7/v1 siblings, while v8 item
    # routes use v8/v10/v12/v2.
    if version == "v5":
        config.endpoints.update(
            {
                "cart_create": {
                    "method": "POST",
                    "base": "orders",
                    "path": "/v4/orders/",
                },
                "cart_get": {
                    "method": "GET",
                    "base": "orders",
                    "path": "/v6/orders/{cart_id}/",
                },
                "order_update": {
                    "method": "PATCH",
                    "base": "orders",
                    "path": "/v7/orders/{cart_id}/",
                },
                "cart_revise": {
                    "method": "POST",
                    "base": "orders",
                    "path": "/v1/orders/{cart_id}/revise",
                },
                "delivery_intervals": {
                    "method": "GET",
                    "base": "orders",
                    "path": "/v1/orders/{cart_id}/intervals",
                },
            }
        )
    elif version == "v8":
        config.endpoints.update(
            {
                "cart_create": {
                    "method": "POST",
                    "base": "orders",
                    "path": "/v8/orders/",
                },
                "cart_get": {
                    "method": "GET",
                    "base": "orders",
                    "path": "/v10/orders/{cart_id}/",
                },
                "order_update": {
                    "method": "PATCH",
                    "base": "orders",
                    "path": "/v12/orders/{cart_id}/",
                },
                "cart_revise": {
                    "method": "POST",
                    "base": "orders",
                    "path": "/v2/orders/{cart_id}/revise",
                },
                "delivery_intervals": {
                    "method": "GET",
                    "base": "orders",
                    "path": "/v3/orders/{cart_id}/intervals",
                },
            }
        )


def import_har(
    path: Path, *, existing: Config | None = None
) -> tuple[Config, dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries = ((payload.get("log") or {}).get("entries")) or []
    config = existing or Config()
    candidates: list[dict[str, Any]] = []
    seen_candidates: set[tuple[str, str, str]] = set()
    observed_api_calls = 0

    for entry in entries:
        request = entry.get("request") if isinstance(entry, dict) else None
        if not isinstance(request, dict):
            continue
        url = str(request.get("url") or "")
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if not any(
            host.endswith(suffix) or host == suffix[1:]
            for suffix in ALLOWED_HOST_SUFFIXES
        ):
            continue
        if "/api/" not in parsed.path:
            continue
        observed_api_calls += 1
        method = str(request.get("method") or "GET").upper()
        headers = _headers(request.get("headers"))
        for name in SESSION_HEADERS:
            if headers.get(name):
                config.headers[name] = headers[name]
        if headers.get("cookie"):
            config.cookies.update(_cookies_from_header(headers["cookie"]))
        for cookie in request.get("cookies") or []:
            name = cookie.get("name")
            if name:
                config.cookies[str(name)] = str(cookie.get("value") or "")
        store_match = STORE_RE.search(parsed.path)
        if store_match:
            config.store_id = store_match.group(1)

        suggested = _suggest_name(method, parsed.path)
        status = (entry.get("response") or {}).get("status")
        if suggested and isinstance(status, int) and 200 <= status < 300:
            _apply_known_cart_version(config, parsed.path)
        candidate_key = (suggested or "", method, parsed.path)
        if suggested and candidate_key not in seen_candidates:
            seen_candidates.add(candidate_key)
            candidates.append(
                {
                    "suggested_name": suggested,
                    "method": method,
                    "host": host,
                    "path": parsed.path,
                    "query": sorted(parse_qs(parsed.query).keys()),
                    "request_headers": {
                        name: (
                            "<redacted>"
                            if name in SECRET_HEADERS or name in SESSION_HEADERS
                            else value
                        )
                        for name, value in headers.items()
                        if name.startswith("x-") or name in SECRET_HEADERS
                    },
                    "json": _redact(_parse_post_data(request)),
                    "response_shape": _response_shape(entry),
                    "status": status,
                }
            )

    report = {
        "source": str(path),
        "observed_5ka_api_calls": observed_api_calls,
        "store_id": config.store_id,
        "captured_session_headers": sorted(config.headers),
        "captured_cookie_names": sorted(config.cookies),
        "private_endpoint_candidates": candidates,
        "note": (
            "Secrets were saved only to the owner-only config. This report "
            "is redacted. "
            "A successful captured cart-item API version is applied without retaining "
            "concrete cart or product ids. Checkout candidates still require review."
        ),
    }
    return config, report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import a local 5ka.ru HAR into an owner-only MCP config."
    )
    parser.add_argument(
        "har", type=Path, help="HAR exported from your own signed-in session"
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Redacted discovery report path (default: config directory)",
    )
    parser.add_argument(
        "--transport",
        choices=("http", "chrome"),
        default=None,
        help=(
            "API transport to save in the config "
            "(Chrome is useful when 5ka blocks HTTP clients)"
        ),
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    config, report = import_har(args.har, existing=load_config())
    if args.transport is not None:
        config.transport = args.transport
    saved = save_config(config)
    report_path = args.report or (config_dir() / "capture-report.json")
    report_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(report_path.parent, 0o700)
    fd = os.open(report_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.chmod(report_path, 0o600)
    print(f"Config saved to {saved}")
    print(f"Redacted endpoint report saved to {report_path}")
    print("No cookie or token values were printed.")


if __name__ == "__main__":
    main()
