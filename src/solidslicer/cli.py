"""`solidslicer` command line: run the MCP server, check the install, slice a file."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="solidslicer", description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("mcp", help="run the MCP server on stdio (default)")
    sub.add_parser("doctor", help="show what was found and how to register the server")
    sl = sub.add_parser("slice", help="slice a model file with the selected PrusaSlicer presets")
    sl.add_argument("model")
    sl.add_argument("--out", help="output folder (default: working folder)")
    sl.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override a PrusaSlicer option")
    args = ap.parse_args(argv)

    if args.cmd in (None, "mcp"):
        from .server import serve
        asyncio.run(serve())
        return 0
    from .config import load_settings, physical_printers
    from .presets import PresetLibrary
    s = load_settings()
    if args.cmd == "doctor":
        sel = PresetLibrary(s.datadir).selected() if s.datadir.exists() else {}
        print(f"PrusaSlicer   : {s.prusaslicer or 'NOT FOUND'}\nSolidCraft CLI: {s.solidcraft_cli or 'NOT FOUND'}")
        print(f"work folder   : {s.workdir}\nselected      : {sel}\nphysical      : {list(physical_printers(s.datadir))}")
        print(f"direct hosts  : {list(s.printers) or 'none (see README)'}\n")
        print("Register with Claude Code:\n  claude mcp add --scope user solidslicer -- uvx --from git+https://github.com/jordanhubbard/SolidSlicer solidslicer mcp")
        return 0 if s.prusaslicer and s.solidcraft_cli else 1
    if args.cmd == "slice":
        from .slicer import choose_presets, slice_model
        ov = {}
        for kv in args.set:
            k, _, v = kv.partition("=")
            ov[k] = {"true": True, "false": False}.get(v.lower(), v)
        model = Path(args.model).resolve()
        out = Path(args.out) if args.out else s.workdir / model.stem
        res = slice_model(s, model, out, choose_presets(s, PresetLibrary(s.datadir), {}), ov)
        print(json.dumps(res.to_dict(), indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
