from __future__ import annotations

from pyaterochka_mcp.client import (
    current_cart_id,
    normalize_cart,
    normalize_delivery_intervals,
    trim_product,
)


def test_trim_catalog_product_prefers_discount():
    raw = {
        "plu": 4429993,
        "name": "Молоко",
        "prices": {"regular": "99.99", "discount": "79.99"},
        "property_clarification": "930 мл",
        "stock_limit": "12.00",
        "is_available": True,
        "has_age_restriction": False,
        "image_links": {"normal": ["https://example.test/milk.jpg"]},
    }
    product = trim_product(raw)
    assert product["id"] == 4429993
    assert product["price"] == 79.99
    assert product["regular_price"] == 99.99
    assert product["quantity_label"] == "930 мл"


def test_normalize_cart_is_stable_across_item_order():
    first = {
        "cart": {
            "cartId": "c1",
            "cartVersion": 7,
            "total": "250.00",
            "items": [
                {"id": "b", "name": "Хлеб", "quantity": 1, "price": 100},
                {"id": "a", "name": "Молоко", "quantity": 1, "price": 150},
            ],
        }
    }
    second = {
        "cart": {
            "cartId": "c1",
            "cartVersion": 7,
            "total": "250.00",
            "items": list(reversed(first["cart"]["items"])),
        }
    }
    cart_a = normalize_cart(first)
    cart_b = normalize_cart(second)
    assert cart_a["total"] == 250
    assert cart_a["fingerprint"] == cart_b["fingerprint"]


def test_normalize_first_party_order_basket():
    raw = {
        "id": "order-cart-1",
        "status": 0,
        "updated_at": "2026-07-26T12:00:00Z",
        "basket": {
            "items": [
                {
                    "product_plu": 4429993,
                    "name": "Молоко",
                    "quantity": "2",
                    "price_reg": "99.99",
                    "price_promo": "79.99",
                }
            ],
            "items_sum": "159.98",
            "delivery_cost": "49",
            "final_sum": "208.98",
        },
    }
    cart = normalize_cart(raw)
    assert cart["cart_id"] == "order-cart-1"
    assert cart["cart_version"] == "2026-07-26T12:00:00Z"
    assert cart["items"][0]["id"] == 4429993
    assert cart["items"][0]["price"] == 79.99
    assert cart["total"] == 208.98


def test_current_cart_id_uses_cart_status():
    raw = {
        "items": [
            {"id": "active-order", "status": 2},
            {"id": "open-cart", "status": 0},
        ]
    }
    assert current_cart_id(raw) == "open-cart"


def test_cart_product_plu_wins_over_line_id():
    cart = normalize_cart(
        {
            "id": "cart-1",
            "basket": {
                "items": [
                    {
                        "id": 999,
                        "product_plu": 42,
                        "name": "Молоко",
                        "quantity": "1",
                    }
                ]
            },
        }
    )
    assert cart["items"][0]["id"] == 42


def test_normalize_current_checkout_totals_and_requirements():
    cart = normalize_cart(
        {
            "id": "cart-1",
            "total_sum": "839.00",
            "delivery_cost": "39.00",
            "interval_delivery": {"uuid": "slot-1"},
            "address": {"flat": "12"},
            "basket": {
                "items": [
                    {
                        "product_plu": 42,
                        "name": "Молоко",
                        "quantity": 1,
                        "price_promo": "129.99",
                    }
                ],
                "total_sum": "800.00",
                "total_discount": "100.00",
                "minimal_items_price": 700,
            },
        }
    )

    assert cart["subtotal"] == 800
    assert cart["total"] == 839
    assert cart["minimum_order_amount"] == 700
    assert cart["amount_to_minimum"] == 0
    assert cart["order_details_ready"] is True


def test_normalize_amount_to_minimum_rounds_up_like_web_checkout():
    cart = normalize_cart(
        {
            "basket": {
                "items": [{"product_plu": 42, "quantity": 1}],
                "total_sum": "129.99",
                "total_discount": "0",
                "minimal_items_price": 700,
            }
        }
    )

    assert cart["amount_to_minimum"] == 571


def test_normalize_delivery_intervals_recognizes_current_express_schema():
    normalized = normalize_delivery_intervals(
        {
            "express_delivery_time": 45,
            "today": {
                "afternoon": [
                    {
                        "uuid": "slot-1",
                        "start": "2026-07-31T14:00:00+03:00",
                        "end": "2026-07-31T16:00:00+03:00",
                    }
                ]
            },
        }
    )

    assert normalized["special"] == [
        {
            "delivery_type": "EXPRESS",
            "delivery_time": "45",
            "delivery_price": None,
            "available": True,
        }
    ]
    assert normalized["intervals"][0]["day"] == "today"
