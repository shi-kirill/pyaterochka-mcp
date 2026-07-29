from __future__ import annotations

import os

from .server import mcp


def main() -> None:
    transport = os.environ.get("PYATEROCHKA_MCP_TRANSPORT", "stdio")
    if transport != "stdio":
        raise RuntimeError(
            "Pyaterochka MCP only permits the local stdio transport. "
            "A remote server needs authentication before it can safely "
            "expose a shopping session."
        )
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
