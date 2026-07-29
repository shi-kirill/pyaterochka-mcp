"""Run 5ka API requests inside the user's existing Google Chrome tab."""

from __future__ import annotations

import asyncio
import base64
import json
import subprocess
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from .security import allowed_5ka_url

MAX_BODY_BYTES = 2_100_000
_allowed_url = allowed_5ka_url  # Backward-compatible private alias.
FORBIDDEN_BROWSER_HEADERS = {
    "accept-encoding",
    "connection",
    "content-length",
    "cookie",
    "host",
    "origin",
    "referer",
    "user-agent",
}


class BrowserBridgeError(RuntimeError):
    """A safe-to-display Chrome bridge failure."""


@dataclass(frozen=True)
class BrowserResponse:
    status_code: int
    content: bytes

    def json(self) -> Any:
        return json.loads(self.content)


def _safe_headers(headers: dict[str, str], *, has_body: bool) -> dict[str, str]:
    result = {
        str(name): str(value)
        for name, value in headers.items()
        if name.lower() not in FORBIDDEN_BROWSER_HEADERS
        and not name.lower().startswith("sec-")
    }
    if has_body and not any(name.lower() == "content-type" for name in result):
        result["Content-Type"] = "application/json"
    return result


def _javascript_applescript(javascript: str) -> str:
    # JSON emitted by this module is ASCII-only. Base64 keeps arbitrary request
    # data out of AppleScript quoting and command-line process arguments.
    encoded = base64.b64encode(javascript.encode("utf-8")).decode("ascii")
    return f"""
set encodedJS to "{encoded}"
set jsCode to "eval(atob('" & encodedJS & "'))"
tell application "Google Chrome"
    repeat with browserWindow in windows
        repeat with browserTab in tabs of browserWindow
            if (URL of browserTab starts with "https://5ka.ru/") then
                return execute browserTab javascript jsCode
            end if
        end repeat
    end repeat
    error "PYATEROCHKA_NO_5KA_TAB"
end tell
"""


def _execute_javascript(javascript: str) -> str:
    try:
        completed = subprocess.run(
            ["/usr/bin/osascript", "-"],
            input=_javascript_applescript(javascript),
            text=True,
            capture_output=True,
            check=True,
            timeout=10,
        )
    except FileNotFoundError as exc:
        raise BrowserBridgeError(
            "Chrome transport is supported only on macOS."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise BrowserBridgeError("Chrome did not answer in time.") from exc
    except subprocess.CalledProcessError as exc:
        diagnostic = f"{exc.stdout}\n{exc.stderr}".lower()
        if "pyaterochka_no_5ka_tab" in diagnostic:
            raise BrowserBridgeError(
                "Open https://5ka.ru/ in Google Chrome and keep that tab available."
            ) from exc
        if "javascript" in diagnostic and (
            "apple event" in diagnostic or "apple events" in diagnostic
        ):
            raise BrowserBridgeError(
                "In Chrome enable View → Developer → "
                "Allow JavaScript from Apple Events."
            ) from exc
        if (
            "application isn't running" in diagnostic
            or "application is not running" in diagnostic
        ):
            raise BrowserBridgeError(
                "Open Google Chrome with a https://5ka.ru/ tab."
            ) from exc
        raise BrowserBridgeError(
            "Chrome could not execute the local 5ka request."
        ) from exc
    return completed.stdout.rstrip("\r\n")


class ChromeBridge:
    """Fetch through a 5ka.ru Chrome tab without changing the visible tab."""

    def __init__(self, *, timeout: float = 20.0) -> None:
        self.timeout = timeout

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any | None = None,
        headers: dict[str, str] | None = None,
    ) -> BrowserResponse:
        return await asyncio.to_thread(
            self._request_sync,
            method,
            url,
            params or {},
            json_body,
            headers or {},
        )

    def _request_sync(
        self,
        method: str,
        url: str,
        params: dict[str, Any],
        json_body: Any | None,
        headers: dict[str, str],
    ) -> BrowserResponse:
        if params:
            encoded_query = urlencode(
                [
                    (str(key), value)
                    for key, value in params.items()
                    if value is not None
                ],
                doseq=True,
            )
            if encoded_query:
                url = f"{url}{'&' if '?' in url else '?'}{encoded_query}"
        if not allowed_5ka_url(url):
            raise BrowserBridgeError(
                "Chrome transport refused a request outside the 5ka.ru domain."
            )

        request_id = uuid.uuid4().hex
        safe_headers = _safe_headers(headers, has_body=json_body is not None)
        options: dict[str, Any] = {
            "method": method.upper(),
            "headers": safe_headers,
            "credentials": "include",
            "mode": "cors",
            "cache": "no-store",
            "redirect": "error",
        }
        if json_body is not None:
            options["body"] = json.dumps(
                json_body, ensure_ascii=False, separators=(",", ":")
            )

        start_script = f"""
(() => {{
  const key = {json.dumps(request_id)};
  const root = window.__pyaterochkaMcpBridge ||
    (window.__pyaterochkaMcpBridge = {{responses: Object.create(null)}});
  root.responses[key] = {{state: "pending"}};
  fetch({json.dumps(url)}, {json.dumps(options, ensure_ascii=True)})
    .then(async response => {{
      const reader = response.body && response.body.getReader();
      if (!reader) {{
        root.responses[key] = {{state: "failed"}};
        return;
      }}
      const decoder = new TextDecoder();
      let body = "";
      let size = 0;
      while (true) {{
        const part = await reader.read();
        if (part.done) break;
        size += part.value.byteLength;
        if (size > {MAX_BODY_BYTES}) {{
          await reader.cancel();
          root.responses[key] = {{state: "too_large", status: response.status}};
          return;
        }}
        body += decoder.decode(part.value, {{stream: true}});
      }}
      body += decoder.decode();
      root.responses[key] = {{state: "done", status: response.status, body}};
    }})
    .catch(() => {{
      root.responses[key] = {{state: "failed"}};
    }});
  return key;
}})()
"""
        poll_script = f"""
(() => {{
  const root = window.__pyaterochkaMcpBridge;
  return JSON.stringify(root && root.responses[{json.dumps(request_id)}] || null);
}})()
"""
        cleanup_script = f"""
(() => {{
  const root = window.__pyaterochkaMcpBridge;
  if (root) delete root.responses[{json.dumps(request_id)}];
  return "ok";
}})()
"""

        _execute_javascript(start_script)
        deadline = time.monotonic() + self.timeout
        try:
            while time.monotonic() < deadline:
                raw = _execute_javascript(poll_script)
                try:
                    result = json.loads(raw)
                except (TypeError, json.JSONDecodeError) as exc:
                    raise BrowserBridgeError(
                        "Chrome returned an unreadable bridge response."
                    ) from exc
                if not result or result.get("state") == "pending":
                    time.sleep(0.1)
                    continue
                if result.get("state") == "too_large":
                    raise BrowserBridgeError(
                        "The 5ka response is too large to expose safely."
                    )
                if result.get("state") != "done":
                    raise BrowserBridgeError(
                        "The request failed inside the 5ka Chrome tab."
                    )
                body = str(result.get("body") or "").encode("utf-8")
                return BrowserResponse(
                    status_code=int(result.get("status") or 0),
                    content=body,
                )
            raise BrowserBridgeError("The 5ka request timed out inside Chrome.")
        finally:
            try:
                _execute_javascript(cleanup_script)
            except BrowserBridgeError:
                pass
