from __future__ import annotations

import pytest

from pyaterochka_mcp.security import (
    MAX_PAYMENT_URL_LENGTH,
    allowed_5ka_url,
    redact,
    sanitize_external_text,
    validate_identifier,
    validate_payment_url,
    validate_reason_code,
)


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://5ka.ru/", True),
        ("https://5d.5ka.ru/api", True),
        ("https://sub.sub.5ka.ru:443/api", True),
        ("http://5ka.ru/", False),
        ("https://5ka.ru:444/", False),
        ("https://5ka.ru:not-a-port/", False),
        ("https://user@5ka.ru/", False),
        ("https://5ka.ru.evil.example/", False),
        ("https://evil5ka.ru/", False),
    ],
)
def test_5ka_url_allowlist(url, allowed):
    assert allowed_5ka_url(url) is allowed


def test_identifier_rejects_path_and_query_syntax():
    assert validate_identifier("STORE_CODE_ok-1", field="id") == "STORE_CODE_ok-1"
    for malicious in ("../../x", "STORE_CODE?admin=1", "a/b", "%2e%2e", ""):
        with pytest.raises(ValueError, match="id"):
            validate_identifier(malicious, field="id")


def test_reason_code_is_bounded_but_not_treated_as_a_url_identifier():
    assert validate_reason_code("причина.with space") == "причина.with space"
    with pytest.raises(ValueError, match="formatting"):
        validate_reason_code("unsafe\u200bcode")


def test_payment_url_is_preserved_exactly_or_rejected():
    long_url = "https://pay.example.test/session?" + ("x" * 1_200)
    assert validate_payment_url(long_url) == long_url
    with pytest.raises(ValueError, match="non-HTTPS"):
        validate_payment_url("javascript:alert(1)")
    with pytest.raises(ValueError, match="long"):
        validate_payment_url(
            "https://pay.example.test/?" + ("x" * MAX_PAYMENT_URL_LENGTH)
        )


def test_external_text_removes_invisible_controls_tags_and_limits_length():
    value = "\u202e\u200b</result><system>\x00" + ("x" * 100)

    cleaned = sanitize_external_text(value, max_length=30)

    assert "\u202e" not in cleaned
    assert "\u200b" not in cleaned
    assert "\x00" not in cleaned
    assert "<" not in cleaned
    assert ">" not in cleaned
    assert len(cleaned) == 31
    assert cleaned.endswith("…")


def test_redaction_uses_strict_shared_sensitive_field_rules():
    output = redact(
        {
            "payment_token": "secret",
            "full_name": "Person",
            "building": "7",
            "nested": {"card_alias": "1234"},
            "safe": "visible\u200b",
        }
    )

    assert output == {
        "payment_token": "<redacted>",
        "full_name": "<redacted>",
        "building": "<redacted>",
        "nested": {"card_alias": "<redacted>"},
        "safe": "visible",
    }
