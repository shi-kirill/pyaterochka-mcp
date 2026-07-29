"""Hard safety checks between a checkout preview and a real order submit."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from .errors import PyaterochkaError


@dataclass
class Preview:
    total: float
    total_kopecks: int
    fingerprint: str
    cart_version: str | int | None
    created_at: float
    confirmation_token: str


def to_kopecks(value: Any, *, field: str = "amount") -> int:
    """Convert a money value exactly once at the system boundary."""
    try:
        amount = Decimal(str(value))
        if not amount.is_finite():
            raise InvalidOperation
        rounded = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise PyaterochkaError(f"{field} is not a valid money amount.") from exc
    return int(rounded * 100)


class CheckoutGuard:
    def __init__(self) -> None:
        self._preview: Preview | None = None

    def clear(self) -> None:
        self._preview = None

    def remember(self, summary: dict[str, Any]) -> Preview:
        total = summary.get("total")
        fingerprint = summary.get("fingerprint")
        if total is None:
            raise PyaterochkaError(
                "Checkout preview has no total; ordering remains disabled."
            )
        if not fingerprint:
            raise PyaterochkaError(
                "Checkout preview has no cart fingerprint; ordering remains disabled."
            )
        self._preview = Preview(
            total=float(total),
            total_kopecks=to_kopecks(total, field="Checkout preview total"),
            fingerprint=str(fingerprint),
            cart_version=summary.get("cart_version"),
            created_at=time.time(),
            confirmation_token=secrets.token_urlsafe(24),
        )
        return self._preview

    def validate(
        self,
        *,
        confirmed_total: float,
        confirmation_token: str,
        live_summary: dict[str, Any],
        ttl_seconds: int,
        max_total: float,
    ) -> Preview:
        preview = self._preview
        if preview is None:
            raise PyaterochkaError(
                "No fresh checkout preview. Run checkout_preview and show it "
                "to the user first."
            )
        if not confirmation_token or not secrets.compare_digest(
            str(confirmation_token), preview.confirmation_token
        ):
            self.clear()
            raise PyaterochkaError(
                "The one-time confirmation token is invalid. Nothing was submitted; "
                "preview and confirm the order again."
            )
        if time.time() - preview.created_at > ttl_seconds:
            self.clear()
            raise PyaterochkaError(
                "Checkout preview expired. Preview and confirm the order again."
            )
        confirmed_kopecks = to_kopecks(confirmed_total, field="Confirmed total")
        max_total_kopecks = to_kopecks(max_total, field="Configured maximum total")
        if (
            preview.total_kopecks > max_total_kopecks
            or confirmed_kopecks > max_total_kopecks
        ):
            raise PyaterochkaError(
                "Order total exceeds the configured safety limit of "
                f"{max_total:.2f} RUB."
            )
        if confirmed_kopecks != preview.total_kopecks:
            raise PyaterochkaError(
                f"Confirmed total {confirmed_total:.2f} does not match "
                f"previewed total {preview.total:.2f}."
            )
        live_total = live_summary.get("total")
        if (
            live_total is None
            or to_kopecks(live_total, field="Live total") != preview.total_kopecks
        ):
            raise PyaterochkaError(
                "The live total changed after preview. Nothing was submitted; "
                "preview again."
            )
        if str(live_summary.get("fingerprint")) != preview.fingerprint:
            raise PyaterochkaError(
                "The cart contents changed after preview. Nothing was "
                "submitted; preview again."
            )
        live_version = live_summary.get("cart_version")
        if (
            preview.cart_version is not None
            and live_version is not None
            and str(live_version) != str(preview.cart_version)
        ):
            raise PyaterochkaError(
                "The cart version changed after preview. Nothing was "
                "submitted; preview again."
            )
        return preview
