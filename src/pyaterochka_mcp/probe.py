"""Read-only command-line smoke test for a captured Pyaterochka session."""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

from .client import PyaterochkaClient
from .config import load_config
from .errors import PyaterochkaError
from .security import sanitize_external_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Test the configured store and catalog without changing a cart."
    )
    parser.add_argument("query", nargs="?", default="молоко")
    parser.add_argument("--limit", type=int, default=3)
    return parser


async def probe(query: str, limit: int) -> tuple[int, dict[str, Any]]:
    config = load_config()
    status: dict[str, Any] = {
        "store_id": config.store_id,
        "browser_session_captured": config.has_browser_session(),
        "query": sanitize_external_text(query, max_length=200),
    }
    if not config.store_id or not config.has_browser_session():
        status["ok"] = False
        status["error"] = "Import a HAR from your own 5ka.ru session first."
        return 2, status
    try:
        async with PyaterochkaClient(config) as client:
            categories = await client.categories()
            products = await client.search(query, limit=max(1, min(limit, 10)))
        status.update(
            {
                "ok": True,
                "category_count": len(categories),
                "products": products,
            }
        )
        return 0, status
    except PyaterochkaError as exc:
        status["ok"] = False
        status["error"] = str(exc)
        return 1, status


def main() -> None:
    args = build_parser().parse_args()
    code, result = asyncio.run(probe(args.query, args.limit))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(code)


if __name__ == "__main__":
    main()
