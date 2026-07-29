from __future__ import annotations

import time

import pytest

from pyaterochka_mcp.checkout_guard import CheckoutGuard
from pyaterochka_mcp.errors import PyaterochkaError


def summary(total: float = 500.0, fingerprint: str = "abc", version: int = 2):
    return {"total": total, "fingerprint": fingerprint, "cart_version": version}


def test_guard_refuses_without_preview():
    guard = CheckoutGuard()
    with pytest.raises(PyaterochkaError, match="No fresh"):
        guard.validate(
            confirmed_total=500,
            confirmation_token="missing",
            live_summary=summary(),
            ttl_seconds=180,
            max_total=10_000,
        )


def test_guard_refuses_changed_cart():
    guard = CheckoutGuard()
    preview = guard.remember(summary())
    with pytest.raises(PyaterochkaError, match="contents changed"):
        guard.validate(
            confirmed_total=500,
            confirmation_token=preview.confirmation_token,
            live_summary=summary(fingerprint="different"),
            ttl_seconds=180,
            max_total=10_000,
        )


def test_guard_refuses_total_mismatch():
    guard = CheckoutGuard()
    preview = guard.remember(summary())
    with pytest.raises(PyaterochkaError, match="does not match"):
        guard.validate(
            confirmed_total=501,
            confirmation_token=preview.confirmation_token,
            live_summary=summary(),
            ttl_seconds=180,
            max_total=10_000,
        )


def test_guard_refuses_expired_preview():
    guard = CheckoutGuard()
    preview = guard.remember(summary())
    preview.created_at = time.time() - 181
    with pytest.raises(PyaterochkaError, match="expired"):
        guard.validate(
            confirmed_total=500,
            confirmation_token=preview.confirmation_token,
            live_summary=summary(),
            ttl_seconds=180,
            max_total=10_000,
        )


def test_guard_accepts_unchanged_cart():
    guard = CheckoutGuard()
    remembered = guard.remember(summary())
    preview = guard.validate(
        confirmed_total=500,
        confirmation_token=remembered.confirmation_token,
        live_summary=summary(),
        ttl_seconds=180,
        max_total=10_000,
    )
    assert preview.total == 500
    assert preview.total_kopecks == 50_000


def test_guard_refuses_wrong_one_time_token_and_consumes_preview():
    guard = CheckoutGuard()
    guard.remember(summary())

    with pytest.raises(PyaterochkaError, match="one-time confirmation token"):
        guard.validate(
            confirmed_total=500,
            confirmation_token="wrong",
            live_summary=summary(),
            ttl_seconds=180,
            max_total=10_000,
        )
    with pytest.raises(PyaterochkaError, match="No fresh"):
        guard.validate(
            confirmed_total=500,
            confirmation_token="wrong",
            live_summary=summary(),
            ttl_seconds=180,
            max_total=10_000,
        )


def test_guard_compares_decimal_money_as_integer_kopecks():
    guard = CheckoutGuard()
    remembered = guard.remember(summary(total=0.1 + 0.2))

    guard.validate(
        confirmed_total=0.30,
        confirmation_token=remembered.confirmation_token,
        live_summary=summary(total="0.30"),
        ttl_seconds=180,
        max_total=10_000,
    )
