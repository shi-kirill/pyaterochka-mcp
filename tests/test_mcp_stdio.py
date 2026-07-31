from __future__ import annotations

import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def test_real_stdio_client_can_initialize_and_list_tools():
    project_root = Path(__file__).resolve().parents[1]
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(project_root / "src")
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "pyaterochka_mcp"],
        cwd=project_root,
        env=environment,
    )

    async with stdio_client(server) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            initialized = await session.initialize()
            tools = await session.list_tools()

    assert initialized.serverInfo.name == "pyaterochka"
    assert {tool.name for tool in tools.tools} >= {
        "pyaterochka_status",
        "search_products",
        "checkout_preview",
        "confirm_order",
        "set_delivery_address",
        "use_address",
        "save_current_address",
        "rename_saved_address",
        "wait_for_order_status",
    }
