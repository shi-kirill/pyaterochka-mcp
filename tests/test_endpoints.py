from __future__ import annotations

from urllib.parse import urlsplit

from pyaterochka_mcp.config import Config
from pyaterochka_mcp.endpoints import render_template, resolve_endpoint


def test_path_placeholder_is_one_encoded_segment_even_for_traversal():
    endpoint = resolve_endpoint(
        Config(),
        "order_get",
        {"order_id": "../../secret"},
    )

    assert urlsplit(endpoint["url"]).path.startswith("/api/ordering/public/v1/orders/")
    assert endpoint["url"].endswith("/%2E%2E%2F%2E%2E%2Fsecret/")


def test_template_does_not_allow_python_attribute_access():
    rendered = render_template(
        "{store_id.__class__}",
        {"store_id": "STORE_CODE"},
    )

    assert rendered == "{store_id.__class__}"


def test_current_address_routes_stay_on_5ka_site():
    suggest = resolve_endpoint(Config(), "address_suggest", {})
    geocode = resolve_endpoint(Config(), "address_geocode", {})

    assert suggest["url"] == "https://5ka.ru/api/maps/suggest/"
    assert geocode["url"] == "https://5ka.ru/api/maps/geocode/"
