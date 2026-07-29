"""Interactive local browser capture without exporting a HAR by hand."""

from __future__ import annotations

import argparse
import asyncio
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import Config, Location, config_dir, load_config, save_config
from .har_import import (
    ALLOWED_HOST_SUFFIXES,
    SESSION_HEADERS,
    STORE_RE,
    _cookies_from_header,
)

ORDER_CREATE_RE = re.compile(r"/api/orders/v\d+/orders/?$")


def _allowed_api_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return (
        any(
            host.endswith(suffix) or host == suffix[1:]
            for suffix in ALLOWED_HOST_SUFFIXES
        )
        and "/api/" in parsed.path
    )


def update_config_from_request(
    config: Config,
    *,
    url: str,
    method: str,
    headers: dict[str, str],
    json_body: Any = None,
) -> bool:
    """Apply one observed request without returning or logging secret values."""
    if not _allowed_api_url(url):
        return False
    changed = False
    lowered_headers = {str(key).lower(): str(value) for key, value in headers.items()}
    for name in SESSION_HEADERS:
        value = lowered_headers.get(name)
        if value and config.headers.get(name) != value:
            config.headers[name] = value
            changed = True
    cookie_header = lowered_headers.get("cookie")
    if cookie_header:
        for name, value in _cookies_from_header(cookie_header).items():
            if config.cookies.get(name) != value:
                config.cookies[name] = value
                changed = True

    parsed = urlparse(url)
    store_match = STORE_RE.search(parsed.path)
    if store_match and config.store_id != store_match.group(1):
        config.store_id = store_match.group(1)
        changed = True

    if (
        method.upper() == "POST"
        and ORDER_CREATE_RE.search(parsed.path)
        and isinstance(json_body, dict)
    ):
        address = json_body.get("address")
        if isinstance(address, dict):
            lat = address.get("lat")
            lon = address.get("lon")
            if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
                location = Location(lat=float(lat), lon=float(lon))
                if config.location.to_dict() != location.to_dict():
                    config.location = location
                    changed = True
        sap_code = json_body.get("sap_code")
        if sap_code and config.store_id != str(sap_code):
            config.store_id = str(sap_code)
            changed = True
    return changed


class BrowserCapture:
    def __init__(self, config: Config) -> None:
        self.config = config
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()
        self._ready_reported = False

    def attach_page(self, page: Any) -> None:
        page.on("request", self._schedule_request)

    def _schedule_request(self, request: Any) -> None:
        task = asyncio.create_task(self._handle_request(request))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _handle_request(self, request: Any) -> None:
        if not _allowed_api_url(request.url):
            return
        try:
            headers = await request.all_headers()
        except Exception:  # noqa: BLE001
            headers = dict(request.headers)
        body: Any = None
        if request.method.upper() in {"POST", "PUT", "PATCH"}:
            try:
                body = request.post_data_json
            except Exception:  # noqa: BLE001
                body = None
        async with self._lock:
            changed = update_config_from_request(
                self.config,
                url=request.url,
                method=request.method,
                headers=headers,
                json_body=body,
            )
            if changed:
                save_config(self.config)
            if (
                not self._ready_reported
                and self.config.store_id
                and self.config.has_browser_session()
            ):
                self._ready_reported = True
                print(
                    "Сессия и магазин распознаны. Добавьте один товар, откройте "
                    "корзину, удалите товар и закройте окно Chrome."
                )

    async def finish(self) -> None:
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
        save_config(self.config)


async def capture_with_chrome(profile_dir: Path) -> Path:
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Browser capture dependency is missing. Run: "
            ".venv/bin/pip install -e '.[capture]'"
        ) from exc

    profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(profile_dir, 0o700)
    config = load_config()
    capture = BrowserCapture(config)
    closed = asyncio.Event()

    async with async_playwright() as playwright:
        try:
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                channel="chrome",
                headless=False,
            )
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "Could not launch local Google Chrome. Install Chrome and retry."
            ) from exc

        context.on("page", capture.attach_page)
        context.on("close", lambda: closed.set())
        for page in context.pages:
            capture.attach_page(page)
        page = context.pages[0] if context.pages else await context.new_page()

        print("Открыт отдельный Chrome для локального захвата сессии.")
        print(
            "Войдите в X5ID. Если аккаунта нет, зарегистрируйтесь в официальном "
            "окне по номеру телефона и введите SMS-код самостоятельно."
        )
        print("Выберите адрес и выполните тест с одним товаром.")
        print("Не переходите к оплате. Когда корзина снова пуста, закройте Chrome.")
        await page.goto("https://5ka.ru/", wait_until="domcontentloaded")
        await closed.wait()
        await capture.finish()

    return save_config(config)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Capture a personal 5ka.ru session in a separate local Chrome window."
        )
    )
    parser.add_argument(
        "--profile-dir",
        type=Path,
        default=None,
        help="Private browser profile directory (default: MCP config directory)",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    profile_dir = args.profile_dir or (config_dir() / "browser-profile")
    try:
        saved = asyncio.run(capture_with_chrome(profile_dir))
    except KeyboardInterrupt:
        print("Capture stopped.")
        return
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"Config saved to {saved}")
    print("No cookie, token, address, or authorization value was printed.")


if __name__ == "__main__":
    main()
