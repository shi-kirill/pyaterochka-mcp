"""Shared trust-boundary checks for URLs, identifiers, and external text."""

from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import urlparse

IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
MAX_ITEM_QUANTITY = 100.0
MAX_PAYMENT_URL_LENGTH = 8_192
SENSITIVE_FIELD_PARTS = (
    "token",
    "password",
    "phone",
    "email",
    "address",
    "card",
    "cvv",
    "cookie",
    "secret",
    "recipient",
    "intercom",
    "door_code",
)
SENSITIVE_EXACT_FIELDS = {
    "street",
    "house",
    "building",
    "flat",
    "entrance",
    "floor",
    "comment",
    "lat",
    "lon",
    "latitude",
    "longitude",
    "location",
    "coordinates",
    "user",
    "full_name",
}


def allowed_5ka_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.username is None
        and parsed.password is None
        and port in (None, 443)
        and (host == "5ka.ru" or host.endswith(".5ka.ru"))
    )


def validate_identifier(value: Any, *, field: str) -> str:
    text = str(value or "")
    if not IDENTIFIER_RE.fullmatch(text):
        raise ValueError(
            f"{field} must contain 1–128 ASCII letters, digits, underscores, "
            "or hyphens."
        )
    return text


def validate_reason_code(value: Any) -> str:
    """Validate an API enum carried in JSON, not interpolated into a URL."""
    text = str(value or "")
    if not 1 <= len(text) <= 100:
        raise ValueError("reason_code must contain between 1 and 100 characters.")
    if sanitize_external_text(text, max_length=100) != text:
        raise ValueError(
            "reason_code contains unsupported control or formatting characters."
        )
    return text


def validate_payment_url(value: Any) -> str:
    """Preserve a payment URL exactly or reject it instead of truncating it."""
    text = str(value or "")
    if not text:
        raise ValueError("The payment provider returned an empty URL.")
    if len(text) > MAX_PAYMENT_URL_LENGTH:
        raise ValueError(
            "The payment provider returned an unexpectedly long URL; it was "
            "not exposed or truncated."
        )
    if sanitize_external_text(text, max_length=MAX_PAYMENT_URL_LENGTH) != text:
        raise ValueError(
            "The payment provider returned a URL with unsafe formatting characters."
        )
    if not allowed_5ka_url(text):
        try:
            parsed = urlparse(text)
            port = parsed.port
        except ValueError as exc:
            raise ValueError("The payment provider returned an invalid URL.") from exc
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or port not in (None, 443)
        ):
            raise ValueError(
                "The payment provider returned a non-HTTPS or credentialed URL."
            )
    return text


def sanitize_external_text(value: Any, *, max_length: int) -> str:
    text = str(value or "")
    cleaned = "".join(
        character
        for character in text
        if unicodedata.category(character) not in {"Cc", "Cf", "Cs"}
    )
    cleaned = cleaned.replace("<", "‹").replace(">", "›")
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > max_length:
        return cleaned[:max_length] + "…"
    return cleaned


def redact(value: Any, *, key: str = "", depth: int = 0) -> Any:
    lowered = key.lower()
    if lowered in SENSITIVE_EXACT_FIELDS or any(
        part in lowered for part in SENSITIVE_FIELD_PARTS
    ):
        return "<redacted>"
    if depth > 8:
        return "<nested data omitted>"
    if isinstance(value, dict):
        return {
            str(item_key): redact(item, key=str(item_key), depth=depth + 1)
            for item_key, item in list(value.items())[:200]
        }
    if isinstance(value, list):
        return [redact(item, depth=depth + 1) for item in value[:100]]
    if isinstance(value, str):
        return sanitize_external_text(value, max_length=1_000)
    return value
