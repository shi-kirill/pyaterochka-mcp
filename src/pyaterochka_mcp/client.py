"""Async client for known catalog routes and locally captured private routes."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from .browser_bridge import BrowserBridgeError, ChromeBridge
from .checkout_guard import to_kopecks
from .config import Config
from .endpoints import resolve_endpoint
from .errors import (
    PyaterochkaAmbiguousMutationError,
    PyaterochkaApiError,
    PyaterochkaAuthError,
    PyaterochkaConfigError,
)
from .security import (
    MAX_ITEM_QUANTITY,
    allowed_5ka_url,
    redact,
    sanitize_external_text,
    validate_identifier,
    validate_payment_url,
    validate_reason_code,
)

DEFAULT_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "User-Agent": "pyaterochka-mcp/0.6.0a5 (unofficial local client)",
    "Referer": "https://5ka.ru/",
}

MAX_JSON_BYTES = 2_000_000
_CART_WRITE_LOCK = asyncio.Lock()
ADDRESS_DETAIL_KEYS = {
    "house",
    "street",
    "flat",
    "entrance",
    "floor",
    "city",
    "region",
}
CATALOG_ENDPOINTS = {
    "find_store",
    "address_suggest",
    "address_geocode",
    "categories",
    "search",
    "category_products",
    "product",
}
CATALOG_EXCLUDED_HEADERS = {
    "authorization",
    "x-authorization",
    "x-session-id",
    "x-capabilities",
    "x-attributes",
    "x-attributes-package",
}


def _amount(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    try:
        return float(
            Decimal(str(value).replace("\xa0", "").replace(" ", "").replace(",", "."))
        )
    except (InvalidOperation, ValueError):
        return None


def _first(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        value = data.get(key)
        if value is not None:
            return value
    return default


def _redact(value: Any, *, depth: int = 0) -> Any:
    return redact(value, depth=depth)


def _price_fields(product: dict[str, Any]) -> tuple[float | None, float | None]:
    prices = product.get("prices")
    if isinstance(prices, dict):
        regular = _amount(prices.get("regular"))
        discounted = _amount(prices.get("discount") or prices.get("cpd_promo_price"))
        return discounted if discounted is not None else regular, regular
    if isinstance(prices, list):
        by_type = {
            str(item.get("placement_type")): _amount(item.get("value"))
            for item in prices
            if isinstance(item, dict)
        }
        regular = by_type.get("regular_primary") or by_type.get("regular")
        discounted = (
            by_type.get("promo_primary")
            or by_type.get("discount")
            or by_type.get("loyalty")
        )
        return discounted if discounted is not None else regular, regular
    promo = _amount(
        _first(product, "price", "price_promo", "promo_price", "current_price")
    )
    regular = _amount(
        _first(product, "regular_price", "price_reg", "old_price", "price_regular")
    )
    return promo if promo is not None else regular, regular


def trim_product(product: dict[str, Any]) -> dict[str, Any]:
    price, regular = _price_fields(product)
    images = (
        product.get("image_links")
        if isinstance(product.get("image_links"), dict)
        else {}
    )
    normal = images.get("normal") if isinstance(images.get("normal"), list) else []
    small = images.get("small") if isinstance(images.get("small"), list) else []
    rating = product.get("rating") if isinstance(product.get("rating"), dict) else {}
    return {
        "id": _first(product, "plu", "id", "product_id"),
        "title": sanitize_external_text(
            _first(product, "name", "title", default=""),
            max_length=200,
        ),
        "price": price,
        "regular_price": regular,
        "quantity_label": sanitize_external_text(
            _first(
                product,
                "property_clarification",
                "quantity_label",
                "weight",
                default="",
            ),
            max_length=100,
        ),
        "unit": sanitize_external_text(
            _first(product, "uom", "unit", default=""),
            max_length=30,
        ),
        "step": _amount(_first(product, "step", "initial_weight_step")),
        "stock_limit": _amount(product.get("stock_limit")),
        "in_stock": bool(_first(product, "is_available", "available", default=True)),
        "age_restricted": bool(product.get("has_age_restriction", False)),
        "rating": _amount(rating.get("rating_average")),
        "image_url": (
            sanitize_external_text(
                (normal or small or [""])[0],
                max_length=1_000,
            )
            or None
        ),
    }


def _walk_for_cart(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    for key in ("cart", "basket"):
        if isinstance(raw.get(key), dict):
            return raw[key]
    data = raw.get("data")
    if isinstance(data, dict):
        for key in ("cart", "basket"):
            if isinstance(data.get(key), dict):
                return data[key]
        return data
    return raw


def _masked_card(value: Any) -> str | None:
    if value is None:
        return None
    digits = "".join(character for character in str(value) if character.isdigit())
    return f"•••• {digits[-4:]}" if len(digits) >= 4 else None


def normalize_payment_method(value: Any) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    return {
        "id": source.get("id"),
        "type": sanitize_external_text(source.get("type"), max_length=30),
        "user_type": sanitize_external_text(source.get("user_type"), max_length=30),
        "name": sanitize_external_text(
            source.get("payment_name") or source.get("name"),
            max_length=200,
        ),
        "card": _masked_card(source.get("card")),
        "bank_name": sanitize_external_text(source.get("bank_name"), max_length=100)
        or None,
        "is_active": bool(source.get("is_active", False)),
    }


def _find_interval(
    value: Any,
    interval_uuid: str,
    *,
    prefix_date: str | None = None,
) -> dict[str, Any] | None:
    if isinstance(value, dict):
        current_prefix = str(value.get("prefix_date") or prefix_date or "") or None
        if str(value.get("uuid") or value.get("interval_uuid") or "") == interval_uuid:
            selected = dict(value)
            if current_prefix is not None:
                selected.setdefault("prefix_date", current_prefix)
            return selected
        for key, item in value.items():
            child_prefix = str(key) if key in {"today", "tomorrow"} else current_prefix
            found = _find_interval(
                item,
                interval_uuid,
                prefix_date=child_prefix,
            )
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _find_interval(
                item,
                interval_uuid,
                prefix_date=prefix_date,
            )
            if found is not None:
                return found
    return None


def normalize_delivery_intervals(raw: Any) -> dict[str, Any]:
    root = raw if isinstance(raw, dict) else {}
    intervals: list[dict[str, Any]] = []
    seen: set[str] = set()

    def walk(value: Any, *, day: str | None = None) -> None:
        if isinstance(value, dict):
            current_day = (
                sanitize_external_text(
                    value.get("prefix_date") or day,
                    max_length=80,
                )
                or None
            )
            uuid_value = value.get("uuid") or value.get("interval_uuid")
            start = value.get("start") or value.get("start_datetime")
            end = value.get("end") or value.get("end_datetime")
            if uuid_value is not None and (start is not None or end is not None):
                key = sanitize_external_text(uuid_value, max_length=128)
                if key not in seen:
                    seen.add(key)
                    intervals.append(
                        {
                            "uuid": key,
                            "day": current_day,
                            "start": sanitize_external_text(start, max_length=80),
                            "end": sanitize_external_text(end, max_length=80),
                            "delivery_price": _amount(
                                value.get("delivery_price") or value.get("price")
                            ),
                            "available": bool(value.get("available", True)),
                        }
                    )
            for key, item in value.items():
                walk(
                    item, day=str(key) if key in {"today", "tomorrow"} else current_day
                )
        elif isinstance(value, list):
            for item in value:
                walk(item, day=day)

    walk(root)
    special: list[dict[str, Any]] = []
    for delivery_type in ("express", "superfast"):
        value = root.get(delivery_type)
        if value is None:
            value = root.get(f"{delivery_type}_delivery_time")
        if isinstance(value, dict):
            delivery_time = (
                sanitize_external_text(value.get("delivery_time"), max_length=100)
                or None
            )
            delivery_price = _amount(value.get("delivery_price"))
            available = bool(value.get("available", True))
        elif value is not None:
            delivery_time = sanitize_external_text(value, max_length=100) or None
            numeric_time = _amount(value)
            delivery_price = None
            available = (
                numeric_time > 0 if numeric_time is not None else bool(delivery_time)
            )
        else:
            continue
        special.append(
            {
                "delivery_type": delivery_type.upper(),
                "delivery_time": delivery_time,
                "delivery_price": delivery_price,
                "available": available,
            }
        )
    return {
        "selection": _redact(root.get("selection")),
        "special": special,
        "intervals": intervals[:100],
        "message": sanitize_external_text(root.get("message"), max_length=500) or None,
    }


def current_cart_id(raw: Any) -> str | None:
    """Return the order id whose upstream status represents an open cart."""
    if not isinstance(raw, dict):
        return None
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    source = data.get("items") if isinstance(data.get("items"), list) else []
    if not source and any(key in data for key in ("id", "order_id")):
        source = [data]
    for item in source:
        if not isinstance(item, dict):
            continue
        status = _first(item, "status", "status_code")
        if status in (0, "0", "CART", "cart"):
            value = _first(item, "id", "order_id", "cart_id")
            if value is not None:
                return str(value)
    return None


def _component_kind(component: dict[str, Any]) -> str:
    value = component.get("kind")
    if isinstance(value, list):
        value = value[0] if value else ""
    return str(value or "").upper()


def _address_details(components: list[Any]) -> dict[str, str]:
    grouped: dict[str, list[str]] = {}
    for component in components:
        if not isinstance(component, dict):
            continue
        kind = _component_kind(component)
        name = sanitize_external_text(component.get("name"), max_length=200)
        if kind and name:
            grouped.setdefault(kind, []).append(name)

    def joined(*kinds: str) -> str:
        values: list[str] = []
        for kind in kinds:
            for value in grouped.get(kind, []):
                if value not in values:
                    values.append(value)
        return ", ".join(values)

    return {
        "house": joined("HOUSE"),
        "street": joined("STREET", "DISTRICT"),
        "flat": joined("APARTMENT"),
        "entrance": joined("ENTRANCE"),
        "floor": joined("LEVEL"),
        "city": joined("LOCALITY"),
        "region": joined("PROVINCE", "REGION"),
        "country": joined("COUNTRY"),
    }


def normalize_address_suggestions(raw: Any, *, limit: int) -> list[dict[str, Any]]:
    root = raw if isinstance(raw, dict) else {}
    source = root.get("results") if isinstance(root.get("results"), list) else []
    suggestions: list[dict[str, Any]] = []
    for item in source[:limit]:
        if not isinstance(item, dict):
            continue
        address = item.get("address") if isinstance(item.get("address"), dict) else {}
        components = (
            address.get("component")
            if isinstance(address.get("component"), list)
            else []
        )
        details = _address_details(components)
        local = ", ".join(
            value for value in (details["street"], details["house"]) if value
        )
        area = ", ".join(
            value
            for value in (
                details["country"],
                details["region"],
                details["city"],
            )
            if value
        )
        display = sanitize_external_text(
            address.get("formatted") or local,
            max_length=500,
        )
        if not display:
            continue
        suggestions.append(
            {
                "display": display,
                "area": area,
                "is_house": bool(details["house"]),
            }
        )
    return suggestions


def normalize_geocode(raw: Any, *, fallback: str) -> dict[str, Any]:
    root = raw if isinstance(raw, dict) else {}
    response = root.get("response") if isinstance(root.get("response"), dict) else {}
    collection = (
        response.get("GeoObjectCollection")
        if isinstance(response.get("GeoObjectCollection"), dict)
        else {}
    )
    members = (
        collection.get("featureMember")
        if isinstance(collection.get("featureMember"), list)
        else []
    )
    geo = (
        members[0].get("GeoObject")
        if members
        and isinstance(members[0], dict)
        and isinstance(members[0].get("GeoObject"), dict)
        else {}
    )
    point = geo.get("Point") if isinstance(geo.get("Point"), dict) else {}
    position = str(point.get("pos") or "").split()
    if len(position) != 2:
        raise PyaterochkaApiError("Address geocoder returned no coordinates.")
    try:
        lon, lat = (float(position[0]), float(position[1]))
    except ValueError as exc:
        raise PyaterochkaApiError(
            "Address geocoder returned invalid coordinates."
        ) from exc
    if not math.isfinite(lat) or not math.isfinite(lon):
        raise PyaterochkaApiError("Address geocoder returned invalid coordinates.")
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise PyaterochkaApiError("Address geocoder returned invalid coordinates.")

    metadata = (
        geo.get("metaDataProperty")
        if isinstance(geo.get("metaDataProperty"), dict)
        else {}
    )
    geocoder = (
        metadata.get("GeocoderMetaData")
        if isinstance(metadata.get("GeocoderMetaData"), dict)
        else {}
    )
    address = (
        geocoder.get("Address") if isinstance(geocoder.get("Address"), dict) else {}
    )
    components = (
        address.get("Components") if isinstance(address.get("Components"), list) else []
    )
    details = _address_details(components)
    display = sanitize_external_text(
        address.get("formatted") or geocoder.get("text") or geo.get("name") or fallback,
        max_length=500,
    )
    return {
        "display": display,
        "lat": lat,
        "lon": lon,
        "details": {key: value for key, value in details.items() if value},
        "is_house": bool(details.get("house")),
    }


def _order_status_value(raw: Any) -> Any:
    if not isinstance(raw, dict):
        return None
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    for key in ("payment_status", "status", "order_status", "status_code"):
        value = data.get(key)
        if value is not None and (not isinstance(value, str) or value.strip()):
            return value
    return None


def _raw_payment_url_from_order(raw: Any) -> Any | None:
    if not isinstance(raw, dict):
        return None
    for key in ("payment_url", "redirect_url", "form_url", "link"):
        value = raw.get(key)
        if value:
            return value
    data = raw.get("data")
    if isinstance(data, dict):
        return _raw_payment_url_from_order(data)
    return None


def _payment_state_resolved(status: Any) -> bool:
    if status is None:
        return False
    if isinstance(status, (int, float)) and not isinstance(status, bool):
        return float(status) not in {0.0, 100.0}
    normalized = str(status).strip().upper().replace("-", "_")
    return normalized not in {
        "",
        "0",
        "100",
        "CART",
        "DEFAULT",
        "PENDING",
        "PROCESSING",
        "IN_PROGRESS",
    }


def normalize_cart(raw: Any) -> dict[str, Any]:
    root = raw if isinstance(raw, dict) else {}
    if isinstance(root.get("data"), dict):
        root = root["data"]
    data = _walk_for_cart(raw)
    items_raw: list[Any] = []
    for key in ("items", "products", "positions", "lines"):
        if isinstance(data.get(key), list):
            items_raw = data[key]
            break

    items: list[dict[str, Any]] = []
    for item in items_raw:
        if not isinstance(item, dict):
            continue
        product = item.get("product") if isinstance(item.get("product"), dict) else item
        price, _regular = _price_fields(product)
        if price is None:
            price = _amount(_first(item, "price", "unit_price", "current_price"))
        items.append(
            {
                "id": _first(product, "plu", "product_plu", "product_id", "sku", "id"),
                "title": sanitize_external_text(
                    _first(product, "name", "title", default=""),
                    max_length=200,
                ),
                "quantity": _amount(
                    _first(item, "quantity", "count", "qty", default=1)
                ),
                "price": price,
                "available": bool(
                    _first(item, "is_available", "available", default=True)
                ),
            }
        )

    full_summary = (
        data.get("full_summary") if isinstance(data.get("full_summary"), dict) else {}
    )
    total = _amount(
        _first(
            root,
            "total",
            "total_price",
            "totalPrice",
            "totalPriceValue",
            "amount",
            "final_sum",
            "total_sum",
        )
    )
    if total is None:
        total = _amount(
            _first(
                data,
                "total",
                "total_price",
                "totalPrice",
                "totalPriceValue",
                "amount",
                "final_sum",
                "total_sum",
            )
        )
    if total is None:
        total = _amount(
            _first(full_summary, "total", "final_sum", "total_sum", "amount")
        )
    subtotal = _amount(
        _first(
            data,
            "subtotal",
            "items_total",
            "totalItemsPrice",
            "items_sum",
            "total_sum",
        )
    )
    if subtotal is None:
        subtotal = _amount(_first(full_summary, "subtotal", "items_total", "items_sum"))
    delivery_fee = _amount(
        _first(
            root,
            "delivery_fee",
            "delivery_cost",
            "deliveryCost",
            default=_first(
                data,
                "delivery_fee",
                "delivery_cost",
                "deliveryCost",
                default=_first(
                    full_summary, "delivery_fee", "delivery_cost", default=0
                ),
            ),
        )
    )
    discount = _amount(
        _first(
            root,
            "discount",
            "total_discount",
            "totalDiscountValue",
            "price_promocode",
            default=_first(
                data,
                "discount",
                "total_discount",
                "price_promocode",
                default=_first(
                    full_summary,
                    "discount",
                    "total_discount",
                    "price_promocode",
                    default=0,
                ),
            ),
        )
    )
    delivery_fee_inferred = False
    if total is not None and subtotal is not None:
        inferred_delivery_fee = total - (subtotal - (discount or 0.0))
        if (
            delivery_fee is None or abs(delivery_fee) <= 0.005
        ) and inferred_delivery_fee > 0.005:
            delivery_fee = inferred_delivery_fee
            delivery_fee_inferred = True
    if total is None and subtotal is not None:
        total = subtotal - (discount or 0.0) + (delivery_fee or 0.0)

    basket_total = _amount(_first(data, "total_sum", "subtotal", "items_sum"))
    basket_discount = (
        _amount(_first(data, "total_discount", "discount", default=0)) or 0.0
    )
    minimum_order_amount = _amount(
        _first(
            data,
            "minimal_items_price",
            "minimum_items_price",
            "minimum_order_amount",
        )
    )
    amount_to_minimum = (
        float(
            math.ceil(
                max(
                    0.0,
                    minimum_order_amount - ((basket_total or 0.0) - basket_discount),
                )
            )
        )
        if minimum_order_amount
        else 0.0
    )
    address = root.get("address") if isinstance(root.get("address"), dict) else {}
    delivery_selection = _first(root, "selection", "interval_delivery", "delivery_time")

    canonical = {
        "items": sorted(
            (
                {
                    "id": str(item.get("id")),
                    "quantity": item.get("quantity"),
                    "price": item.get("price"),
                }
                for item in items
            ),
            key=lambda item: item["id"],
        ),
        "total": total,
        "delivery_selection": delivery_selection,
        "payment_active_id": (
            root.get("payment_active", {}).get("id")
            if isinstance(root.get("payment_active"), dict)
            else None
        ),
    }
    fingerprint = hashlib.sha256(
        json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()

    return {
        "cart_id": _first(
            root,
            "cart_id",
            "cartId",
            "order_id",
            "id",
            default=_first(data, "cart_id", "cartId", "basket_id", "id"),
        ),
        "cart_version": _first(
            root,
            "cart_version",
            "cartVersion",
            "version",
            "updated_at",
            "modified_at",
            default=_first(data, "cart_version", "cartVersion", "version"),
        ),
        "items": items,
        "item_count": len(items),
        "subtotal": subtotal,
        "discount": discount or 0.0,
        "delivery_fee": delivery_fee or 0.0,
        "delivery_fee_inferred": delivery_fee_inferred,
        "total": total,
        "available_for_checkout": _first(
            root,
            "available_for_checkout",
            "availableForCheckout",
            default=_first(data, "available_for_checkout", "availableForCheckout"),
        ),
        "minimum_order_amount": minimum_order_amount,
        "amount_to_minimum": amount_to_minimum,
        "delivery_selection": _redact(delivery_selection),
        "order_details_ready": bool(address.get("flat")),
        "payment_method": (
            normalize_payment_method(root.get("payment_active"))
            if isinstance(root.get("payment_active"), dict)
            else None
        ),
        "alerts": [
            {
                "type": item.get("type"),
                "message": sanitize_external_text(
                    _first(item, "message", "title", "description"),
                    max_length=500,
                ),
            }
            for item in (root.get("alerts") or [])[:20]
            if isinstance(item, dict)
        ],
        "has_age_restriction": bool(root.get("has_age_restriction", False)),
        "fingerprint": fingerprint,
    }


class PyaterochkaClient:
    def __init__(self, config: Config) -> None:
        self.config = config
        self._client: httpx.AsyncClient | None = None
        self._browser: ChromeBridge | None = None

    async def __aenter__(self) -> PyaterochkaClient:
        if self.config.transport == "chrome":
            self._browser = ChromeBridge(timeout=20.0)
        else:
            cookies = httpx.Cookies()
            for name, value in self.config.cookies.items():
                cookies.set(
                    str(name),
                    str(value),
                    domain=".5ka.ru",
                    path="/",
                )
            self._client = httpx.AsyncClient(
                headers=DEFAULT_HEADERS,
                cookies=cookies,
                timeout=httpx.Timeout(20.0),
                follow_redirects=False,
            )
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self._browser = None

    def _variables(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        values = {
            "store_id": (
                validate_identifier(self.config.store_id, field="store_id")
                if self.config.store_id is not None
                else None
            ),
            "mode": self.config.mode,
            "lat": self.config.location.lat,
            "lon": self.config.location.lon,
        }
        values.update(extra or {})
        return values

    async def _request(
        self,
        name: str,
        *,
        variables: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        json_body: Any | None = None,
    ) -> Any:
        if self._client is None and self._browser is None:
            raise PyaterochkaConfigError("Client used outside its async context.")
        spec = resolve_endpoint(self.config, name, self._variables(variables))
        if not allowed_5ka_url(str(spec["url"])):
            raise PyaterochkaConfigError(
                f"Endpoint {name!r} points outside the allowed 5ka.ru HTTPS domain."
            )
        method = spec["method"]
        query = dict(spec.get("query") or {})
        query.update({k: v for k, v in (params or {}).items() if v is not None})
        body = json_body if json_body is not None else spec.get("json")
        headers = {str(k): str(v) for k, v in (spec.get("headers") or {}).items()}
        request_headers = {**self.config.headers, **headers}
        if name in CATALOG_ENDPOINTS:
            request_headers = {
                key: value
                for key, value in request_headers.items()
                if key.lower() not in CATALOG_EXCLUDED_HEADERS
            }
        can_retry = method in {"GET", "HEAD", "OPTIONS"}
        attempts = 3 if can_retry else 1

        for attempt in range(attempts):
            try:
                if self._browser is not None:
                    response = await self._browser.request(
                        method,
                        spec["url"],
                        params=query or None,
                        json_body=body,
                        headers=request_headers,
                    )
                    response_status = response.status_code
                    response_content = response.content
                else:
                    assert self._client is not None
                    async with self._client.stream(
                        method,
                        spec["url"],
                        params=query or None,
                        json=body,
                        headers=request_headers or None,
                    ) as streamed:
                        content = bytearray()
                        async for chunk in streamed.aiter_bytes():
                            content.extend(chunk)
                            if len(content) > MAX_JSON_BYTES:
                                raise PyaterochkaApiError(
                                    f"Response from {name} is too large to "
                                    "expose safely."
                                )
                        response_status = streamed.status_code
                        response_content = bytes(content)
            except httpx.DecodingError as exc:
                raise PyaterochkaApiError(
                    f"Invalid compressed response from {name}; it was not retried."
                ) from exc
            except (httpx.HTTPError, BrowserBridgeError) as exc:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.35 * (attempt + 1))
                    continue
                raise PyaterochkaApiError(
                    f"Network error calling {name}. The request was not "
                    "automatically retried if it could change upstream state."
                ) from exc

            if response_status in (401, 403):
                raise PyaterochkaAuthError(
                    f"Pyaterochka rejected {name} with HTTP {response_status}. "
                    "Refresh the local browser capture; do not paste cookies into chat."
                )
            if 300 <= response_status < 400:
                raise PyaterochkaApiError(
                    f"Pyaterochka unexpectedly redirected {name}; the redirect "
                    "was not followed to protect the captured session.",
                    status=response_status,
                )
            if response_status >= 500 and attempt + 1 < attempts:
                await asyncio.sleep(0.35 * (attempt + 1))
                continue
            if response_status >= 400:
                raise PyaterochkaApiError(
                    f"Pyaterochka API error on {name}: HTTP {response_status}",
                    status=response_status,
                )
            if len(response_content) > MAX_JSON_BYTES:
                raise PyaterochkaApiError(
                    f"Response from {name} is too large to expose safely."
                )
            try:
                return json.loads(response_content)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PyaterochkaApiError(f"Non-JSON response from {name}.") from exc

        raise PyaterochkaApiError(f"Failed to call {name}.")

    def _require_store(self) -> str:
        if not self.config.store_id:
            raise PyaterochkaConfigError(
                "No delivery store selected. Use find_nearest_store(..., select=true) "
                "or set_store first."
            )
        return validate_identifier(self.config.store_id, field="store_id")

    async def find_store(self, lat: float, lon: float) -> dict[str, Any]:
        raw = await self._request("find_store", params={"lat": lat, "lon": lon})
        source = raw if isinstance(raw, dict) else {}
        return {
            "sap_code": _first(source, "sap_code", "store_id", "id"),
            "store_id": _first(source, "store_id", "sap_code", "id"),
            "name": sanitize_external_text(
                _first(source, "name", "title", default=""),
                max_length=200,
            ),
            "shop_address": sanitize_external_text(
                _first(source, "shop_address", "address", default=""),
                max_length=300,
            ),
            "lat": _amount(_first(source, "lat", "latitude")),
            "lon": _amount(_first(source, "lon", "longitude")),
        }

    async def address_suggestions(
        self, query: str, *, limit: int = 5
    ) -> list[dict[str, Any]]:
        raw = await self._request("address_suggest", params={"text": query})
        return normalize_address_suggestions(raw, limit=max(1, min(limit, 10)))

    async def resolve_delivery_address(self, address: str) -> dict[str, Any]:
        raw = await self._request("address_geocode", params={"geocode": address})
        resolved = normalize_geocode(raw, fallback=address)
        if not resolved["is_house"]:
            raise PyaterochkaConfigError(
                "The address did not resolve to a specific house. Choose an exact "
                "house from search_delivery_addresses first."
            )
        store = await self.find_store(resolved["lat"], resolved["lon"])
        store_id = store.get("sap_code") or store.get("store_id")
        if not store_id:
            raise PyaterochkaConfigError(
                "Pyaterochka found no delivery store for this address."
            )
        return {
            **resolved,
            "store_id": validate_identifier(store_id, field="store_id"),
        }

    async def apply_delivery_address(
        self,
        *,
        lat: float,
        lon: float,
        store_id: str,
        details: dict[str, str],
        courier_comment: str = "",
        picker_comment: str = "",
    ) -> dict[str, Any]:
        store_id = validate_identifier(store_id, field="store_id")
        async with _CART_WRITE_LOCK:
            cart_id = await self._current_cart_id(required=False)
            if cart_id is None:
                return {"upstream_cart_updated": False, "cart": None}
            live = await self._request("cart_get", variables={"cart_id": cart_id})
            live_root = live.get("data") if isinstance(live.get("data"), dict) else live
            address = dict(live_root.get("address") or {})
            address.update(
                {
                    key: value
                    for key, value in details.items()
                    if key in ADDRESS_DETAIL_KEYS
                }
            )
            address.update({"lat": lat, "lon": lon})
            raw = await self._request(
                "order_update",
                variables={"cart_id": cart_id},
                json_body={
                    "sap_code": store_id,
                    "address": address,
                    "comment": str(courier_comment)[:500],
                    "picker_comment": str(picker_comment)[:500],
                },
            )
            return {"upstream_cart_updated": True, "cart": normalize_cart(raw)}

    async def current_delivery_profile(self) -> dict[str, Any]:
        """Read the selected delivery data for owner-only local persistence."""
        store_id = self._require_store()
        if not self.config.location.is_set():
            raise PyaterochkaConfigError(
                "No delivery location is configured. Select an address first."
            )

        selected_profile = next(
            (
                saved
                for saved in self.config.saved_addresses.values()
                if saved.store_id == store_id
                and saved.lat == self.config.location.lat
                and saved.lon == self.config.location.lon
            ),
            None,
        )
        address: dict[str, Any] = (
            dict(selected_profile.details) if selected_profile is not None else {}
        )
        courier_comment = (
            selected_profile.courier_comment if selected_profile is not None else ""
        )
        picker_comment = (
            selected_profile.picker_comment if selected_profile is not None else ""
        )
        cart_id = await self._current_cart_id(required=False)
        if cart_id is not None:
            live = await self._request("cart_get", variables={"cart_id": cart_id})
            live_root = live.get("data") if isinstance(live.get("data"), dict) else live
            if isinstance(live_root.get("address"), dict):
                address = live_root["address"]
            live_store_id = live_root.get("sap_code") or live_root.get("store_id")
            if live_store_id:
                store_id = validate_identifier(live_store_id, field="store_id")
            courier_comment = str(live_root.get("comment") or "")[:500]
            picker_comment = str(live_root.get("picker_comment") or "")[:500]

        lat = _amount(address.get("lat"))
        lon = _amount(address.get("lon"))
        return {
            "display": str(
                self.config.location.label
                or (selected_profile.display if selected_profile is not None else None)
                or address.get("formatted")
                or address.get("full_address")
                or "Saved delivery address"
            ),
            "lat": lat if lat is not None else self.config.location.lat,
            "lon": lon if lon is not None else self.config.location.lon,
            "store_id": store_id,
            "details": {
                key: str(value)
                for key, value in address.items()
                if key in ADDRESS_DETAIL_KEYS and value is not None
            },
            "courier_comment": courier_comment,
            "picker_comment": picker_comment,
        }

    async def categories(self) -> list[dict[str, Any]]:
        self._require_store()
        raw = await self._request(
            "categories",
            params={
                "mode": self.config.mode,
                "include_restrict": "true",
                "include_subcategories": 1,
            },
        )
        source = raw if isinstance(raw, list) else []
        result: list[dict[str, Any]] = []
        for parent in source:
            if not isinstance(parent, dict):
                continue
            children = parent.get("categories") or parent.get("children") or []
            result.append(
                {
                    "id": parent.get("id"),
                    "name": sanitize_external_text(parent.get("name"), max_length=200),
                    "children": [
                        {
                            "id": child.get("id"),
                            "name": sanitize_external_text(
                                child.get("name"), max_length=200
                            ),
                        }
                        for child in children
                        if isinstance(child, dict)
                    ],
                }
            )
        return result

    async def search(self, query: str, *, limit: int = 20) -> list[dict[str, Any]]:
        self._require_store()
        raw = await self._request(
            "search",
            params={
                "mode": self.config.mode,
                "include_restrict": "true",
                "q": query,
                "limit": max(1, min(limit, 50)),
            },
        )
        products = raw.get("products") if isinstance(raw, dict) else []
        return [
            trim_product(item) for item in products or [] if isinstance(item, dict)
        ][:limit]

    async def category_products(
        self, category_id: str, *, limit: int = 30
    ) -> list[dict[str, Any]]:
        self._require_store()
        category_id = validate_identifier(category_id, field="category_id")
        raw = await self._request(
            "category_products",
            variables={"category_id": category_id},
            params={
                "mode": self.config.mode,
                "include_restrict": "true",
                "limit": max(1, min(limit, 100)),
            },
        )
        products = raw.get("products") if isinstance(raw, dict) else []
        return [
            trim_product(item) for item in products or [] if isinstance(item, dict)
        ][:limit]

    async def product(self, product_id: str) -> dict[str, Any]:
        self._require_store()
        raw = await self._product_raw(product_id)
        result = trim_product(raw)
        result["description"] = sanitize_external_text(
            _first(raw, "description", "description_md", default=""),
            max_length=2_000,
        )
        result["ingredients"] = sanitize_external_text(
            _first(raw, "ingredients", default=""),
            max_length=2_000,
        )
        result["attributes"] = [
            {
                "name": sanitize_external_text(item.get("name"), max_length=200),
                "value": sanitize_external_text(item.get("value"), max_length=500),
                "unit": sanitize_external_text(item.get("uom"), max_length=30),
            }
            for item in (raw.get("attributes") or [])[:40]
            if isinstance(item, dict)
        ]
        return result

    async def _product_raw(self, product_id: str) -> dict[str, Any]:
        self._require_store()
        product_id = validate_identifier(product_id, field="product_id")
        raw = await self._request(
            "product",
            variables={"product_id": product_id},
            params={"mode": self.config.mode, "include_restrict": "true"},
        )
        return raw if isinstance(raw, dict) else {}

    async def _current_cart_id(self, *, required: bool = True) -> str | None:
        raw = await self._request("cart_list")
        value = current_cart_id(raw)
        if required and value is None:
            raise PyaterochkaConfigError(
                "No open Pyaterochka cart exists for this session."
            )
        return (
            validate_identifier(value, field="cart_id") if value is not None else None
        )

    async def _create_cart(self) -> tuple[str, Any]:
        store_id = self._require_store()
        if not self.config.location.is_set():
            raise PyaterochkaConfigError(
                "Creating a cart requires delivery coordinates. Select a store "
                "with find_nearest_store(..., select=true) first."
            )
        address = {
            "lat": self.config.location.lat,
            "lon": self.config.location.lon,
        }
        profile = next(
            (
                saved
                for saved in self.config.saved_addresses.values()
                if saved.store_id == store_id
                and saved.lat == self.config.location.lat
                and saved.lon == self.config.location.lon
            ),
            None,
        )
        body: dict[str, Any] = {
            "address": address,
            "is_active": True,
            "type": "delivery",
            "sap_code": store_id,
            "replacement": "delete",
        }
        raw = await self._request(
            "cart_create",
            json_body=body,
        )
        value = (
            _first(raw, "id", "order_id", "cart_id") if isinstance(raw, dict) else None
        )
        if value is None:
            raise PyaterochkaApiError("Created cart response has no order id.")
        cart_id = validate_identifier(value, field="cart_id")
        if profile is not None:
            address.update(
                {
                    key: detail
                    for key, detail in profile.details.items()
                    if key in ADDRESS_DETAIL_KEYS
                }
            )
            raw = await self._request(
                "order_update",
                variables={"cart_id": cart_id},
                json_body={
                    "sap_code": store_id,
                    "address": address,
                    "comment": str(profile.courier_comment)[:500],
                    "picker_comment": str(profile.picker_comment)[:500],
                },
            )
        return cart_id, raw

    async def get_cart(self) -> dict[str, Any]:
        cart_id = await self._current_cart_id(required=False)
        if cart_id is None:
            return normalize_cart({"basket": {"items": [], "total_sum": 0}})
        raw = await self._request("cart_get", variables={"cart_id": cart_id})
        return normalize_cart(raw)

    async def delivery_intervals(self) -> dict[str, Any]:
        cart_id = await self._current_cart_id(required=True)
        raw = await self._request("delivery_intervals", variables={"cart_id": cart_id})
        return normalize_delivery_intervals(raw)

    async def select_delivery_interval(
        self, delivery_type: str, interval_uuid: str | None = None
    ) -> dict[str, Any]:
        cart_id = await self._current_cart_id(required=True)
        normalized_type = delivery_type.strip().upper()
        if normalized_type not in {"EXPRESS", "SUPERFAST", "INTERVAL"}:
            raise PyaterochkaConfigError(
                "delivery_type must be EXPRESS, SUPERFAST, or INTERVAL."
            )
        if normalized_type in {"EXPRESS", "SUPERFAST"}:
            live_raw = await self._request("cart_get", variables={"cart_id": cart_id})
            live_selection = live_raw.get("selection")
            selected_type = (
                str(live_selection.get("delivery_type") or "").upper()
                if isinstance(live_selection, dict)
                else str(live_raw.get("delivery_type") or "").upper()
            )
            if selected_type == normalized_type:
                result = normalize_cart(live_raw)
                result["delivery_selection_source"] = "already_active"
                return result
        # The API accepts only lowercase enum values; uppercase is rejected with 422.
        body: dict[str, Any] = {"delivery_type": normalized_type.lower()}
        if normalized_type == "INTERVAL":
            if not interval_uuid:
                raise PyaterochkaConfigError(
                    "interval_uuid is required for INTERVAL delivery."
                )
            intervals_raw = await self._request(
                "delivery_intervals", variables={"cart_id": cart_id}
            )
            selected = _find_interval(intervals_raw, interval_uuid)
            if selected is None:
                raise PyaterochkaConfigError(
                    "The selected interval is no longer available."
                )
            required_fields = ("start", "end", "prefix_date")
            missing_fields = [key for key in required_fields if not selected.get(key)]
            if missing_fields:
                raise PyaterochkaConfigError(
                    "The selected interval response is missing its time or day prefix."
                )
            interval_delivery = {key: selected[key] for key in required_fields}
            body["interval_delivery"] = interval_delivery
            body["interval_uuid"] = interval_uuid
        raw = await self._request(
            "order_update",
            variables={"cart_id": cart_id},
            json_body=body,
        )
        return normalize_cart(raw)

    async def payment_methods(self) -> dict[str, Any]:
        raw = await self._request("payment_methods")
        root = raw if isinstance(raw, dict) else {}
        methods = [
            normalize_payment_method(item)
            for item in (root.get("payments") or [])
            if isinstance(item, dict)
        ]
        return {
            "active_payment_method_id": root.get("active_payment_method_id"),
            "methods": methods,
        }

    async def select_payment_method(self, payment_method_id: int) -> dict[str, Any]:
        if payment_method_id < 1:
            raise PyaterochkaConfigError(
                "payment_method_id must be a positive integer."
            )
        raw_methods = await self._request("payment_methods")
        methods = (
            raw_methods.get("payments")
            if isinstance(raw_methods, dict)
            and isinstance(raw_methods.get("payments"), list)
            else []
        )
        selected = next(
            (
                item
                for item in methods
                if isinstance(item, dict)
                and str(item.get("id")) == str(payment_method_id)
            ),
            None,
        )
        if selected is None:
            raise PyaterochkaConfigError(
                "Unknown payment method id. List payment methods again."
            )
        updated = await self._request(
            "payment_method_select",
            json_body={"active_payment_method_id": payment_method_id},
        )
        cart_id = await self._current_cart_id(required=True)
        live_raw = await self._request("cart_get", variables={"cart_id": cart_id})
        loyalty_type = "coupon" if live_raw.get("coupon_name") else "no_loyalty"
        refreshed = await self._request(
            "order_update",
            variables={"cart_id": cart_id},
            json_body={
                "should_calc_loyalty": True,
                "loyalty_type": loyalty_type,
            },
        )
        updated_root = updated if isinstance(updated, dict) else {}
        return {
            "selected": normalize_payment_method(selected),
            "active_payment_method_id": updated_root.get(
                "active_payment_method_id", payment_method_id
            ),
            "cart": normalize_cart(refreshed),
        }

    async def set_order_details(
        self,
        *,
        flat: str | None = None,
        entrance: str | None = None,
        floor: str | None = None,
        courier_comment: str | None = None,
        picker_comment: str | None = None,
    ) -> dict[str, Any]:
        cart_id = await self._current_cart_id(required=True)
        live = await self._request("cart_get", variables={"cart_id": cart_id})
        address = dict(live.get("address") or {})
        for key, value in {
            "flat": flat,
            "entrance": entrance,
            "floor": floor,
        }.items():
            if value is not None:
                address[key] = value
        loyalty_type = "coupon" if live.get("coupon_name") else "no_loyalty"
        raw = await self._request(
            "order_update",
            variables={"cart_id": cart_id},
            json_body={
                "address": address,
                "comment": courier_comment
                if courier_comment is not None
                else live.get("comment"),
                "picker_comment": picker_comment
                if picker_comment is not None
                else live.get("picker_comment"),
                "should_calc_loyalty": True,
                "loyalty_type": loyalty_type,
            },
        )
        return normalize_cart(raw)

    @staticmethod
    def _cart_quantity(cart: dict[str, Any], product_id: str) -> float:
        item = next(
            (
                item
                for item in cart.get("items", [])
                if str(item.get("id")) == str(product_id)
            ),
            None,
        )
        return float(_amount(item.get("quantity")) or 0.0) if item else 0.0

    async def _reconcile_cart_mutation(
        self,
        *,
        cart_id: str,
        operation: str,
        original_error: PyaterochkaApiError,
        product_id: str | None = None,
        expected_quantity: float | None = None,
        expect_empty: bool = False,
    ) -> dict[str, Any]:
        """Resolve a failed write by reading server state exactly once.

        Some order API routes can return HTTP 5xx after committing the write.
        Retrying the write would risk duplicate quantities, so only a GET is
        allowed here.
        """
        try:
            live_raw = await self._request("cart_get", variables={"cart_id": cart_id})
            live = normalize_cart(live_raw)
        except Exception as verification_error:  # noqa: BLE001
            raise PyaterochkaAmbiguousMutationError(
                f"{operation} returned an ambiguous error and the live cart "
                "could not be verified. Do not retry the mutation; view the "
                "cart first."
            ) from verification_error

        applied = expect_empty and live["item_count"] == 0
        if product_id is not None and expected_quantity is not None:
            actual = self._cart_quantity(live, product_id)
            applied = abs(actual - float(expected_quantity)) <= 1e-9

        if not applied:
            raise PyaterochkaAmbiguousMutationError(
                f"{operation} returned an ambiguous error and the live cart "
                "does not prove the requested final state. Do not retry the "
                "mutation; inspect the cart and set an exact quantity."
            ) from original_error

        live["mutation_reconciled"] = True
        live["mutation_warning"] = (
            f"{operation} returned an error after the requested final state "
            "was observed in the live cart. The write was not retried."
        )
        return live

    async def add_to_cart(self, product_id: str, quantity: float) -> dict[str, Any]:
        product_id = validate_identifier(product_id, field="product_id")
        if not math.isfinite(quantity) or quantity <= 0 or quantity > MAX_ITEM_QUANTITY:
            raise PyaterochkaConfigError(
                f"quantity must be finite and between 0 and {MAX_ITEM_QUANTITY:g}."
            )
        # A shopping account normally has one shared server-side cart. Serialize
        # this process's mutations so parallel MCP tool calls cannot race.
        async with _CART_WRITE_LOCK:
            cart_id = await self._current_cart_id(required=False)
            if cart_id is None:
                cart_id, _created = await self._create_cart()

            live = await self._request("cart_get", variables={"cart_id": cart_id})
            normalized = normalize_cart(live)
            existing = next(
                (
                    item
                    for item in normalized["items"]
                    if str(item.get("id")) == str(product_id)
                ),
                None,
            )
            if existing is not None:
                target = float(existing.get("quantity") or 0) + quantity
                if target > MAX_ITEM_QUANTITY:
                    raise PyaterochkaConfigError(
                        "Resulting cart quantity would exceed the per-item "
                        f"limit of {MAX_ITEM_QUANTITY:g}."
                    )
                try:
                    raw = await self._request(
                        "cart_set",
                        variables={
                            "cart_id": cart_id,
                            "product_id": product_id,
                            "quantity": target,
                        },
                    )
                except PyaterochkaApiError as exc:
                    if exc.status is not None and exc.status < 500:
                        raise
                    return await self._reconcile_cart_mutation(
                        cart_id=cart_id,
                        operation="Updating a cart item",
                        original_error=exc,
                        product_id=product_id,
                        expected_quantity=target,
                    )
            else:
                product = await self._product_raw(product_id)
                if not product:
                    raise PyaterochkaApiError("Product response is empty.")
                plu = _first(product, "plu", "id", "product_id", default=product_id)
                uom = _first(product, "uom", "unit")
                if not uom:
                    raise PyaterochkaApiError(
                        "Product response has no unit required by the cart API."
                    )
                try:
                    raw = await self._request(
                        "cart_add",
                        variables={"cart_id": cart_id, "product_id": product_id},
                        json_body={"plu": plu, "qty": quantity, "uom": uom},
                    )
                except PyaterochkaApiError as exc:
                    if exc.status is not None and exc.status < 500:
                        raise
                    return await self._reconcile_cart_mutation(
                        cart_id=cart_id,
                        operation="Adding a cart item",
                        original_error=exc,
                        product_id=product_id,
                        expected_quantity=quantity,
                    )
                added = normalize_cart(raw)
                added_item = next(
                    (
                        item
                        for item in added["items"]
                        if str(item.get("id")) == str(product_id)
                    ),
                    None,
                )
                actual = _amount(added_item.get("quantity")) if added_item else None
                if actual is not None and abs(actual - quantity) > 1e-9:
                    try:
                        raw = await self._request(
                            "cart_set",
                            variables={
                                "cart_id": cart_id,
                                "product_id": product_id,
                                "quantity": quantity,
                            },
                        )
                    except PyaterochkaApiError as exc:
                        if exc.status is not None and exc.status < 500:
                            raise
                        return await self._reconcile_cart_mutation(
                            cart_id=cart_id,
                            operation="Correcting a cart item quantity",
                            original_error=exc,
                            product_id=product_id,
                            expected_quantity=quantity,
                        )
            result = normalize_cart(raw)
            if result["cart_id"] is None:
                result = normalize_cart(
                    await self._request("cart_get", variables={"cart_id": cart_id})
                )
        return result

    async def set_cart_item(self, product_id: str, quantity: float) -> dict[str, Any]:
        product_id = validate_identifier(product_id, field="product_id")
        if not math.isfinite(quantity) or quantity < 0 or quantity > MAX_ITEM_QUANTITY:
            raise PyaterochkaConfigError(
                f"quantity must be finite and between 0 and {MAX_ITEM_QUANTITY:g}."
            )
        async with _CART_WRITE_LOCK:
            cart_id = await self._current_cart_id(required=quantity > 0)
            if cart_id is None:
                return normalize_cart({"basket": {"items": [], "total_sum": 0}})
            endpoint = "cart_delete" if quantity == 0 else "cart_set"
            try:
                raw = await self._request(
                    endpoint,
                    variables={
                        "cart_id": cart_id,
                        "product_id": product_id,
                        "quantity": quantity,
                    },
                )
            except PyaterochkaApiError as exc:
                if exc.status is not None and exc.status < 500:
                    raise
                return await self._reconcile_cart_mutation(
                    cart_id=cart_id,
                    operation=(
                        "Removing a cart item"
                        if quantity == 0
                        else "Setting a cart item quantity"
                    ),
                    original_error=exc,
                    product_id=product_id,
                    expected_quantity=quantity,
                )
            result = normalize_cart(raw)
            if result["cart_id"] is None:
                result = normalize_cart(
                    await self._request("cart_get", variables={"cart_id": cart_id})
                )
        return result

    async def clear_cart(self) -> dict[str, Any]:
        async with _CART_WRITE_LOCK:
            cart_id = await self._current_cart_id(required=False)
            if cart_id is None:
                return normalize_cart({"basket": {"items": [], "total_sum": 0}})
            try:
                raw = await self._request("cart_clear", variables={"cart_id": cart_id})
            except PyaterochkaApiError as exc:
                if exc.status is not None and exc.status < 500:
                    raise
                return await self._reconcile_cart_mutation(
                    cart_id=cart_id,
                    operation="Clearing the cart",
                    original_error=exc,
                    expect_empty=True,
                )
            result = normalize_cart(raw)
            if result["cart_id"] is None:
                result = normalize_cart(
                    await self._request("cart_get", variables={"cart_id": cart_id})
                )
        return result

    async def checkout_preview(self) -> dict[str, Any]:
        cart_id = await self._current_cart_id(required=True)
        live_raw = await self._request("cart_get", variables={"cart_id": cart_id})
        summary = normalize_cart(live_raw)
        methods_raw = await self._request("payment_methods")
        methods = (
            methods_raw.get("payments")
            if isinstance(methods_raw, dict)
            and isinstance(methods_raw.get("payments"), list)
            else []
        )
        active_id_before = (
            live_raw.get("payment_active", {}).get("id")
            if isinstance(live_raw.get("payment_active"), dict)
            else methods_raw.get("active_payment_method_id")
            if isinstance(methods_raw, dict)
            else None
        )
        preferred_id = self.config.checkout.preferred_payment_method_id
        preferred_raw = next(
            (
                item
                for item in methods
                if isinstance(item, dict) and str(item.get("id")) == str(preferred_id)
            ),
            None,
        )
        preferred_normalized = (
            normalize_payment_method(preferred_raw)
            if preferred_raw is not None
            else None
        )
        preferred_is_linked = bool(
            preferred_normalized
            and (
                (
                    str(preferred_normalized.get("type") or "").lower()
                    in {"card", "sberpay"}
                    and preferred_normalized.get("card")
                )
                or (
                    str(preferred_normalized.get("type") or "").lower() == "sbp"
                    and preferred_normalized.get("bank_name")
                )
            )
        )
        preferred_payment = {
            "configured_id": preferred_id,
            "available": preferred_raw is not None,
            "linked": preferred_is_linked,
            "status": (
                "not_configured"
                if preferred_id is None
                else "unavailable"
                if preferred_raw is None
                else "not_linked"
                if not preferred_is_linked
                else "already_active"
                if str(active_id_before) == str(preferred_id)
                else "pending"
            ),
        }
        if (
            preferred_id is not None
            and preferred_is_linked
            and str(active_id_before) != str(preferred_id)
        ):
            await self._request(
                "payment_method_select",
                json_body={"active_payment_method_id": preferred_id},
            )
            loyalty_type = "coupon" if live_raw.get("coupon_name") else "no_loyalty"
            await self._request(
                "order_update",
                variables={"cart_id": cart_id},
                json_body={
                    "should_calc_loyalty": True,
                    "loyalty_type": loyalty_type,
                },
            )
            live_raw = await self._request("cart_get", variables={"cart_id": cart_id})
            summary = normalize_cart(live_raw)
            preferred_payment["status"] = "applied"

        revision_raw: Any = {}
        if summary["items"] and not summary["amount_to_minimum"]:
            revision_raw = await self._request(
                "cart_revise", variables={"cart_id": cart_id}
            )
            live_raw = await self._request("cart_get", variables={"cart_id": cart_id})
            summary = normalize_cart(live_raw)
        revision = revision_raw if isinstance(revision_raw, dict) else {}
        changed_products = revision.get("products")
        if not isinstance(changed_products, list):
            changed_products = []
        active_id = (
            live_raw.get("payment_active", {}).get("id")
            if isinstance(live_raw.get("payment_active"), dict)
            else methods_raw.get("active_payment_method_id")
            if isinstance(methods_raw, dict)
            else None
        )
        active_method = next(
            (
                item
                for item in methods
                if isinstance(item, dict) and str(item.get("id")) == str(active_id)
            ),
            None,
        )
        blocking_alerts = [
            item
            for item in summary["alerts"]
            if str(item.get("type") or "").lower()
            not in {"info", "non-critical", "non_critical"}
        ]
        delivery_selected = bool(summary.get("delivery_selection"))
        payment_selected = active_method is not None
        missing_requirements: list[str] = []
        if not summary["items"]:
            missing_requirements.append("cart_items")
        if summary["amount_to_minimum"]:
            missing_requirements.append("minimum_order_amount")
        if not delivery_selected:
            missing_requirements.append("delivery_interval")
        if not summary.get("order_details_ready"):
            missing_requirements.append("flat")
        if not payment_selected:
            missing_requirements.append("payment_method")
        if changed_products:
            missing_requirements.append("revised_items")
        if blocking_alerts:
            missing_requirements.append("blocking_alerts")
        if summary.get("available_for_checkout") is False:
            missing_requirements.append("checkout_unavailable")
        payment_requires_external_confirmation = bool(
            active_method
            and (
                (
                    str(active_method.get("type") or "").lower() == "card"
                    and not active_method.get("card")
                )
                or (
                    str(active_method.get("type") or "").lower() == "sbp"
                    and not active_method.get("bank_name")
                )
                or (
                    str(active_method.get("type") or "").lower() == "sberpay"
                    and not active_method.get("card")
                )
            )
        )
        summary.update(
            {
                "revision": {
                    "changed_item_count": len(changed_products),
                    "sum_before": _amount(revision.get("sum_before")),
                    "sum_recalculated": _amount(revision.get("sum_recalculated")),
                    "items": [
                        {
                            "id": _first(item, "plu", "product_plu", "id"),
                            "title": sanitize_external_text(
                                _first(item, "name", "title", default=""),
                                max_length=200,
                            ),
                            "available": bool(
                                _first(item, "available", "is_available", default=True)
                            ),
                        }
                        for item in changed_products[:50]
                        if isinstance(item, dict)
                    ],
                },
                "payment_method": (
                    normalize_payment_method(active_method)
                    if active_method is not None
                    else summary.get("payment_method")
                ),
                "payment_requires_external_confirmation": (
                    payment_requires_external_confirmation
                ),
                "preferred_payment": preferred_payment,
                "missing_requirements": missing_requirements,
                "ready_for_submit": bool(
                    summary["total"] is not None and not missing_requirements
                ),
            }
        )
        return summary

    async def submit_order(
        self, *, confirmed_total: float, cart: dict[str, Any]
    ) -> dict[str, Any]:
        cart_id_value = cart.get("cart_id")
        if not cart_id_value:
            raise PyaterochkaConfigError("Checkout preview has no cart id.")
        cart_id = validate_identifier(cart_id_value, field="cart_id")
        if cart.get("total") is None or not cart.get("fingerprint"):
            raise PyaterochkaConfigError(
                "Checkout preview lacks a total or fingerprint; nothing was submitted."
            )
        live_raw = await self._request("cart_get", variables={"cart_id": cart_id})
        final_cart = normalize_cart(live_raw)
        if to_kopecks(final_cart.get("total"), field="Final live total") != to_kopecks(
            confirmed_total, field="Confirmed total"
        ) or str(final_cart.get("fingerprint")) != str(cart.get("fingerprint")):
            raise PyaterochkaConfigError(
                "The cart changed during the final pre-submit check. Nothing was "
                "submitted; preview and confirm the order again."
            )
        expected_version = cart.get("cart_version")
        final_version = final_cart.get("cart_version")
        if (
            expected_version is not None
            and final_version is not None
            and str(expected_version) != str(final_version)
        ):
            raise PyaterochkaConfigError(
                "The cart version changed during the final pre-submit check. "
                "Nothing was submitted; preview and confirm the order again."
            )
        active = (
            live_raw.get("payment_active")
            if isinstance(live_raw.get("payment_active"), dict)
            else None
        )
        if not active or active.get("id") is None:
            raise PyaterochkaConfigError(
                "No active payment method. Select one before checkout."
            )
        payment_id = active["id"]
        payment_type = sanitize_external_text(active.get("type"), max_length=30).lower()
        variables = {"cart_id": cart_id}
        body: dict[str, Any] = {"payment_active_id": payment_id}
        if payment_type == "card":
            endpoint = "pay_linked_card" if active.get("card") else "pay_unlinked_card"
            if endpoint == "pay_unlinked_card":
                body["return_url"] = "https://5ka.ru/cart/payment/"
        elif payment_type == "sbp":
            endpoint = (
                "pay_linked_sbp" if active.get("bank_name") else "pay_unlinked_sbp"
            )
            if endpoint == "pay_unlinked_sbp":
                body["sbp_back_deeplink"] = (
                    "fiveappdelivery://delivery/backlink/pay/sbp"
                )
        elif payment_type == "sberpay":
            endpoint = (
                "pay_linked_sberpay" if active.get("card") else "pay_unlinked_sberpay"
            )
            body["sberpay_back_deeplink"] = "dostavka://sberpay.link"
        else:
            raise PyaterochkaConfigError(
                f"Unsupported payment type {payment_type!r}; nothing was submitted."
            )
        raw = await self._request(
            endpoint,
            variables=variables,
            json_body=body,
        )
        raw_payment_url = (
            raw.get("form_url") or raw.get("link") if isinstance(raw, dict) else None
        )
        payment_url = None
        payment_url_error = None
        if raw_payment_url is not None:
            try:
                payment_url = validate_payment_url(raw_payment_url)
            except ValueError as exc:
                # The pay POST may already have created an order. Preserve the
                # remaining response and report the invalid link explicitly
                # instead of converting the entire result into an ambiguous
                # submit failure.
                payment_url_error = str(exc)
        result = _redact(raw)
        if not isinstance(result, dict):
            return {"result": result}
        result.pop("form_url", None)
        result.pop("link", None)
        return {
            **result,
            "requires_external_payment": bool(raw_payment_url),
            "payment_url": payment_url,
            **(
                {"payment_url_error": payment_url_error}
                if payment_url_error is not None
                else {}
            ),
        }

    async def active_orders(self) -> Any:
        raw = await self._request("active_orders")
        return _redact(raw)

    async def order_history(self, *, limit: int = 10) -> Any:
        raw = await self._request(
            "order_history",
            params={"limit": max(1, min(limit, 50))},
        )
        return _redact(raw)

    async def order_details(self, order_id: str) -> Any:
        order_id = validate_identifier(order_id, field="order_id")
        raw = await self._request(
            "order_get",
            variables={"order_id": order_id},
        )
        return _redact(raw)

    async def wait_for_order_status(
        self,
        order_id: str,
        *,
        timeout_seconds: float = 30,
        poll_interval_seconds: float = 2,
    ) -> dict[str, Any]:
        order_id = validate_identifier(order_id, field="order_id")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        attempts = 0
        while True:
            attempts += 1
            raw = await self._request(
                "order_get",
                variables={"order_id": order_id},
            )
            status = _order_status_value(raw)
            raw_payment_url = _raw_payment_url_from_order(raw)
            payment_url = None
            payment_url_error = None
            if raw_payment_url is not None:
                try:
                    payment_url = validate_payment_url(raw_payment_url)
                except ValueError as exc:
                    payment_url_error = str(exc)
            resolved = _payment_state_resolved(status) or raw_payment_url is not None
            if resolved or loop.time() >= deadline:
                redacted_order = _redact(raw)
                if isinstance(redacted_order, dict):
                    for key in ("payment_url", "redirect_url", "form_url", "link"):
                        redacted_order.pop(key, None)
                return {
                    "order": redacted_order,
                    "status": sanitize_external_text(status, max_length=80)
                    if isinstance(status, str)
                    else status,
                    "payment_state_resolved": resolved,
                    "timed_out": not resolved,
                    "attempts": attempts,
                    "requires_external_payment": raw_payment_url is not None,
                    "payment_url": payment_url,
                    **(
                        {"payment_url_error": payment_url_error}
                        if payment_url_error is not None
                        else {}
                    ),
                }
            remaining = deadline - loop.time()
            await asyncio.sleep(min(poll_interval_seconds, max(0, remaining)))

    async def cancel_reasons(self) -> Any:
        raw = await self._request("cancel_reasons")
        return _redact(raw)

    async def cancel_order(
        self, order_id: str, reason_code: str, comment: str | None = None
    ) -> Any:
        order_id = validate_identifier(order_id, field="order_id")
        reason_code = validate_reason_code(reason_code)
        body = {"reason": reason_code}
        if comment:
            body["reason_other"] = comment
        raw = await self._request(
            "order_cancel",
            variables={"order_id": order_id},
            json_body=body,
        )
        return _redact(raw)
