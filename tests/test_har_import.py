from __future__ import annotations

import json

from pyaterochka_mcp.har_import import import_har


def test_har_import_extracts_session_without_leaking_values(tmp_path):
    har = {
        "log": {
            "entries": [
                {
                    "request": {
                        "method": "GET",
                        "url": (
                            "https://5d.5ka.ru/api/catalog/v3/stores/STORE_CODE/search"
                            "?mode=delivery&q=milk"
                        ),
                        "headers": [
                            {"name": "x-app-version", "value": "1.2.3"},
                            {"name": "x-device-id", "value": "device-secret"},
                            {"name": "x-authorization", "value": "x-auth-secret"},
                            {"name": "x-user-segments", "value": "catalog-test"},
                            {"name": "Origin", "value": "https://5ka.ru"},
                            {"name": "Sec-Fetch-Site", "value": "same-site"},
                            {
                                "name": "Cookie",
                                "value": "session=session-secret; foo=bar",
                            },
                        ],
                        "cookies": [],
                    },
                    "response": {
                        "status": 200,
                        "content": {
                            "text": json.dumps(
                                {
                                    "cart": {
                                        "items": [
                                            {
                                                "product_id": 123,
                                                "title": "Молоко",
                                                "quantity": 1,
                                            }
                                        ],
                                        "total": 99.9,
                                        "address": "Очень секретный адрес",
                                    }
                                }
                            )
                        },
                    },
                },
                {
                    "request": {
                        "method": "POST",
                        "url": "https://5ka.ru/api/cart/update",
                        "headers": [
                            {"name": "Authorization", "value": "Bearer secret-token"},
                            {"name": "x-device-id", "value": "device-secret"},
                        ],
                        "postData": {
                            "text": json.dumps(
                                {"product_id": 123, "phone": "+79990000000"}
                            )
                        },
                    },
                    "response": {
                        "status": 200,
                        "content": {
                            "text": json.dumps(
                                {
                                    "cart": {
                                        "items": [
                                            {
                                                "product_id": 123,
                                                "title": "Молоко",
                                                "quantity": 1,
                                            }
                                        ],
                                        "total": 99.9,
                                        "address": "Очень секретный адрес",
                                    }
                                }
                            )
                        },
                    },
                },
            ]
        }
    }
    path = tmp_path / "capture.har"
    path.write_text(json.dumps(har), encoding="utf-8")
    config, report = import_har(path)
    assert config.store_id == "STORE_CODE"
    assert config.cookies["session"] == "session-secret"
    assert config.headers["x-device-id"] == "device-secret"
    assert config.headers["x-authorization"] == "x-auth-secret"
    assert config.headers["x-user-segments"] == "catalog-test"
    assert config.headers["origin"] == "https://5ka.ru"
    assert config.headers["sec-fetch-site"] == "same-site"
    report_text = json.dumps(report)
    assert "session-secret" not in report_text
    assert "secret-token" not in report_text
    assert "device-secret" not in report_text
    assert "x-auth-secret" not in report_text
    assert "+79990000000" not in report_text
    assert "Очень секретный адрес" not in report_text
    candidate = report["private_endpoint_candidates"][0]
    assert candidate["response_shape"]["cart"]["total"] == "number"


def test_har_import_recognizes_order_as_cart_routes(tmp_path):
    har = {
        "log": {
            "entries": [
                {
                    "request": {
                        "method": "GET",
                        "url": "https://5d.5ka.ru/api/orders/v3/orders/?in_action=true",
                        "headers": [],
                    },
                    "response": {"status": 200, "content": {}},
                },
                {
                    "request": {
                        "method": "PUT",
                        "url": (
                            "https://5d.5ka.ru/api/orders/v8/orders/cart-id/"
                            "item/4429993/"
                        ),
                        "headers": [],
                        "postData": {"text": '{"qty":2}'},
                    },
                    "response": {"status": 200, "content": {}},
                },
                {
                    "request": {
                        "method": "GET",
                        "url": (
                            "https://5ka.ru/api/ordering/public/v1/orders/"
                            "reason-to-cancel"
                        ),
                        "headers": [],
                    },
                    "response": {"status": 200, "content": {}},
                },
            ]
        }
    }
    path = tmp_path / "capture.har"
    path.write_text(json.dumps(har), encoding="utf-8")
    _config, report = import_har(path)
    names = {
        candidate["suggested_name"]
        for candidate in report["private_endpoint_candidates"]
    }
    assert names == {"cart_list", "cart_set", "cancel_reasons"}


def test_har_import_applies_cart_item_version_without_ids(tmp_path):
    har = {
        "log": {
            "entries": [
                {
                    "request": {
                        "method": "POST",
                        "url": (
                            "https://5d.5ka.ru/api/orders/v5/orders/"
                            "private-cart-id/item/"
                        ),
                        "headers": [],
                    },
                    "response": {"status": 200, "content": {}},
                }
            ]
        }
    }
    path = tmp_path / "capture.har"
    path.write_text(json.dumps(har), encoding="utf-8")
    config, _report = import_har(path)
    serialized = json.dumps(config.endpoints)
    assert config.endpoints["cart_add"]["path"] == "/v5/orders/{cart_id}/item/"
    assert config.endpoints["cart_set"]["path"] == (
        "/v5/orders/{cart_id}/item/{product_id}/"
    )
    assert config.endpoints["cart_get"]["path"] == "/v6/orders/{cart_id}/"
    assert config.endpoints["order_update"]["path"] == "/v7/orders/{cart_id}/"
    assert config.endpoints["cart_revise"]["path"] == ("/v1/orders/{cart_id}/revise")
    assert "private-cart-id" not in serialized
