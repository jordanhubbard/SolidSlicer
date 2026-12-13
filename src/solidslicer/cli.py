# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Jordan Hubbard
"""`solidslicer` command line: run the MCP server, or check the install."""

from __future__ import annotations

import argparse
import asyncio
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="solidslicer", description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("mcp", help="run the MCP server on stdio (default)")
    sub.add_parser("doctor", help="show what was found and how to register the server")
    args = ap.parse_args(argv)
    if args.cmd in (None, "mcp"):
        from .server import serve
        asyncio.run(serve())
        return 0
    from .config import config_path, load_settings
    s = load_settings()
    print(f"SolidCraft CLI: {s.solidcraft_cli or 'NOT FOUND'}\nwork folder   : {s.workdir}")
    print(f"slicer        : {s.slicer or 'system default app for .' + s.format}\nconfig        : {config_path()}\n")
    print("Register with Claude Code:\n  claude mcp add --scope user solidslicer -- uvx --from git+https://github.com/jordanhubbard/SolidSlicer solidslicer mcp")
    return 0 if s.solidcraft_cli else 1


if __name__ == "__main__":
    sys.exit(main())
