"""Known first-party routes plus configurable checkout routes."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any
from urllib.parse import quote

from .config import Config
from .errors import EndpointNotConfiguredError, PyaterochkaConfigError

DEFAULT_ENDPOINTS: dict[str, dict[str, Any]] = {
    "find_store": {
        "method": "GET",
        "base": "catalog",
        "path": "/orders/v1/orders/stores/",
    },
    "address_suggest": {
        "method": "GET",
        "base": "site",
        "path": "/api/maps/suggest/",
    },
    "address_geocode": {
        "method": "GET",
        "base": "site",
        "path": "/api/maps/geocode/",
    },
    "categories": {
        "method": "GET",
        "base": "catalog",
        "path": "/catalog/v3/stores/{store_id}/categories",
    },
    "search": {
        "method": "GET",
        "base": "catalog",
        "path": "/catalog/v3/stores/{store_id}/search",
    },
    "category_products": {
        "method": "GET",
        "base": "catalog",
        "path": "/catalog/v2/stores/{store_id}/categories/{category_id}/products",
    },
    "product": {
        "method": "GET",
        "base": "catalog",
        "path": "/catalog/v2/stores/{store_id}/products/{product_id}",
    },
    # The current 5ka.ru client represents a cart as an order with status CART.
    # These routes were recovered from the public web bundle. They remain
    # overrideable because X5 rolls order API versions out behind feature flags.
    "cart_list": {
        "method": "GET",
        "base": "orders",
        "path": "/v3/orders/",
        "query": {"in_action": "true"},
    },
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
    "cart_add": {
        "method": "POST",
        "base": "orders",
        "path": "/v8/orders/{cart_id}/item/",
    },
    "cart_set": {
        "method": "PUT",
        "base": "orders",
        "path": "/v8/orders/{cart_id}/item/{product_id}/",
        "json": {"qty": "{quantity}"},
    },
    "cart_delete": {
        "method": "DELETE",
        "base": "orders",
        "path": "/v8/orders/{cart_id}/item/{product_id}/",
    },
    "cart_clear": {
        "method": "DELETE",
        "base": "orders",
        "path": "/v8/orders/{cart_id}/items/",
    },
    "delivery_intervals": {
        "method": "GET",
        "base": "orders",
        "path": "/v3/orders/{cart_id}/intervals",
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
    "payment_methods": {
        "method": "GET",
        "base": "orders",
        "path": "/v1/payment-methods",
    },
    "payment_method_select": {
        "method": "PUT",
        "base": "orders",
        "path": "/v1/payment-methods",
    },
    "pay_linked_card": {
        "method": "POST",
        "base": "orders",
        "path": "/v1/orders/{cart_id}/pay-by-linked-card",
    },
    "pay_unlinked_card": {
        "method": "POST",
        "base": "orders",
        "path": "/v1/orders/{cart_id}/pay-by-unlinked-card",
    },
    "pay_linked_sbp": {
        "method": "POST",
        "base": "orders",
        "path": "/v1/orders/{cart_id}/pay-by-linked-sbp",
    },
    "pay_unlinked_sbp": {
        "method": "POST",
        "base": "orders",
        "path": "/v1/orders/{cart_id}/pay-by-unlinked-sbp",
    },
    "pay_linked_sberpay": {
        "method": "POST",
        "base": "orders",
        "path": "/v1/orders/{cart_id}/pay-by-linked-sberpay",
    },
    "pay_unlinked_sberpay": {
        "method": "POST",
        "base": "orders",
        "path": "/v1/orders/{cart_id}/pay-by-unlinked-sberpay",
    },
    "active_orders": {
        "method": "GET",
        "base": "catalog",
        "path": "/ordering/public/v1/orders/active",
    },
    "order_history": {
        "method": "GET",
        "base": "catalog",
        "path": "/ordering/public/v1/orders",
    },
    "order_get": {
        "method": "GET",
        "base": "catalog",
        "path": "/ordering/public/v1/orders/{order_id}/",
    },
    "cancel_reasons": {
        "method": "GET",
        "base": "catalog",
        "path": "/ordering/public/v1/orders/reason-to-cancel",
    },
    "order_cancel": {
        "method": "POST",
        "base": "catalog",
        "path": "/ordering/public/v1/orders/{order_id}/cancel",
    },
}

_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def render_template(value: Any, variables: dict[str, Any]) -> Any:
    """Render placeholders while preserving non-string values.

    If a template is exactly ``"{quantity}"`` and quantity is an integer, the
    rendered result remains an integer. Embedded placeholders are rendered as
    text.
    """
    if isinstance(value, str):
        exact = _PLACEHOLDER_RE.fullmatch(value)
        if exact:
            key = exact.group(1)
            if key in variables:
                return variables[key]
        return _PLACEHOLDER_RE.sub(
            lambda match: str(variables.get(match.group(1), match.group(0))),
            value,
        )
    if isinstance(value, list):
        return [render_template(item, variables) for item in value]
    if isinstance(value, dict):
        return {key: render_template(item, variables) for key, item in value.items()}
    return value


def render_path_template(value: str, variables: dict[str, Any]) -> str:
    """Encode every dynamic value as one URL path segment."""
    return _PLACEHOLDER_RE.sub(
        # ``quote(..., safe="")`` intentionally leaves RFC 3986 unreserved
        # dots alone. Encode them too so a defensive caller that forgot input
        # validation still cannot turn ``..`` into path traversal.
        lambda match: quote(
            str(variables.get(match.group(1), match.group(0))),
            safe="",
        ).replace(".", "%2E"),
        value,
    )


def resolve_endpoint(
    config: Config, name: str, variables: dict[str, Any]
) -> dict[str, Any]:
    if name in DEFAULT_ENDPOINTS:
        spec = deepcopy(DEFAULT_ENDPOINTS[name])
        spec.update(deepcopy(config.endpoints.get(name) or {}))
    elif name in config.endpoints:
        spec = deepcopy(config.endpoints[name])
    else:
        hint = (
            "Capture the corresponding request from your own signed-in 5ka.ru "
            "session and add it under config.endpoints."
        )
        raise EndpointNotConfiguredError(f"Endpoint {name!r} is not configured. {hint}")

    if "url" in spec:
        url = render_path_template(str(spec["url"]), variables)
    else:
        base_key = str(spec.get("base") or "catalog")
        base_url = config.base_urls.get(base_key)
        if not base_url:
            raise PyaterochkaConfigError(
                f"Unknown API base {base_key!r} for endpoint {name!r}."
            )
        path = render_path_template(str(spec.get("path") or ""), variables)
        url = base_url.rstrip("/") + "/" + str(path).lstrip("/")

    return {
        **spec,
        "name": name,
        "method": str(spec.get("method") or "GET").upper(),
        "url": url,
        "query": render_template(spec.get("query") or {}, variables),
        "json": render_template(spec.get("json"), variables),
    }
