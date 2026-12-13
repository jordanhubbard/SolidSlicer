# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Jordan Hubbard
"""The SolidSlicer MCP server.

Separation of concerns: SolidSlicer designs and checks the part, then hands a model file to the
user's slicer. Profiles, slicing, supports and printing stay in the slicer, so any slicer works.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from . import __version__
from .config import Settings, config_path, load_settings
from .lint import lint
from .multicolor import make_multicolor
from .upstream import SolidCraft, SolidCraftError

FORMATS = ("3mf", "stl", "obj")

INSTRUCTIONS = """\
SolidSlicer: design printable parts in SolidCraft, then hand them to the user's slicer.

1. Model with SolidCraft's tools (find_commands / call_command / batch). Millimetres. Prefer ONE solid body:
   join parts with solid.combine; delete or join construction/tool bodies.
2. Look with `screenshot` and `measure`. Critique printability yourself (flat base on Z=0, overhangs
   steeper than 45 degrees need support, walls >= ~1.2 mm) and propose improvements to the user.
3. `check_printability` before handing off: it refuses overlapping or open bodies, which slicers mishandle.
4. Colour: `appearance.assign` (bodies or faces) gives parts their colours; a 3MF export then assigns each
   colour its own filament for multi-material printers, and the reply lists which filament is which colour.
5. `send_to_slicer` saves the design and opens the model in the user's slicer, where they choose
   printer, material and supports, slice and print. `export_model` just writes a 3MF/STL/OBJ.
SolidSlicer does not slice or print: never claim print times or support settings; the slicer decides those.
"""


def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


_BODIES = {"type": "array", "items": {"type": "string"}, "description": "bodies to include (default: every body)"}
_NAME = {"type": "string", "description": "file name stem, e.g. 'turtle'"}
_FORMAT = {"type": "string", "enum": list(FORMATS), "description": "model format (default from config, normally 3mf)"}
_MULTI = {"type": "boolean", "description": "3MF only: assign each colour (appearance.assign) its own filament so multi-material "
          "printers (Bambu AMS, Prusa MMU, Orca) print it in colour. Default: on when the design has 2+ colours"}

OWN_TOOLS = [
    types.Tool(name="solidslicer_status", description="SolidCraft connection, working folder, the configured slicer and the slicers SolidCraft found.",
               input_schema=_schema({})),
    types.Tool(name="list_slicers", description="Slicers SolidCraft found on this machine (ids usable as `slicer`).",
               input_schema=_schema({})),
    types.Tool(name="check_printability", description="Check the design before export: overlapping bodies, open (non-watertight) bodies, "
               "size, and the build volume if configured. Returns ok, errors and warnings.",
               input_schema=_schema({"bodies": _BODIES})),
    types.Tool(name="export_model", description="Check, save the design (.sc) and export a 3MF/STL/OBJ into the working folder. "
               "Refuses designs that fail check_printability unless force=true.",
               input_schema=_schema({"name": _NAME, "format": _FORMAT, "bodies": _BODIES, "multicolor": _MULTI,
                                     "force": {"type": "boolean", "default": False}}, ["name"])),
    types.Tool(name="send_to_slicer", description="Check, save and export the design, then open it in the user's slicer "
               "(the configured one, or the app the OS associates with the file type). The user slices and prints there.",
               input_schema=_schema({"name": _NAME, "format": _FORMAT, "bodies": _BODIES, "multicolor": _MULTI,
                                     "slicer": {"type": "string", "description": "override: 'system' or a slicer id/name from list_slicers"},
                                     "design_path": {"type": "string", "description": "open this saved .sc design in a new tab first and send it"}},
                                    ["name"])),
]
OWN_NAMES = {t.name for t in OWN_TOOLS}


def open_with_system(path: Path) -> None:
    """Open a file with the OS's default application for its type."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _colours(path: Path) -> int:
    """Distinct colours used in a 3MF's base materials (0 when it has none)."""
    import re
    import zipfile
    with zipfile.ZipFile(path) as z:
        xml = z.read("3D/3dmodel.model").decode("utf-8", "replace")
    return len({c[:7].upper() for c in re.findall(r'displaycolor="([^"]+)"', xml)})


def _find_slicer(found: list[dict], want: str) -> dict | None:
    w = want.lower()
    return next((s for s in found if w in (str(s.get("id", "")).lower(), str(s.get("name", "")).lower())), None)


def open_with_app(entry: dict, path: Path) -> bool:
    """Open `path` in a slicer from SolidCraft's file.slicers list; False if it cannot be resolved."""
    program = entry.get("program") or ""
    if program == "open" and sys.platform == "darwin":
        icon = entry.get("icon") or ""
        app = icon.split(".app/")[0] + ".app" if ".app/" in icon else ""
        if not app:
            return False
        subprocess.Popen(["open", "-a", app, str(path)])
        return True
    if program and Path(program).exists():
        subprocess.Popen([program, str(path)], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    return False


class App:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or load_settings()
        self.sc = SolidCraft(self.settings)

    @staticmethod
    def _text(obj) -> types.TextContent:
        return types.TextContent(type="text", text=json.dumps(obj, indent=2))

    def _dir(self, name: str) -> Path:
        stem = "".join(c if c.isalnum() or c in "-_." else "_" for c in name).strip("._") or "design"
        return self.settings.workdir / stem

    async def _measure(self) -> dict:
        res = await self.sc.call("measure", {})
        if res.is_error:
            raise SolidCraftError("measure: " + "".join(getattr(c, "text", "") for c in res.content)[:300])
        return json.loads(next(c.text for c in res.content if c.type == "text"))

    async def _check(self, bodies: list[str] | None) -> dict:
        m = await self._measure()
        if bodies:
            missing = set(bodies) - {b["name"] for b in m.get("bodies", [])}
            if missing:
                raise ValueError(f"no such bodies: {sorted(missing)}")
            m = {**m, "bodies": [b for b in m["bodies"] if b["name"] in bodies]}
        names = [b["name"] for b in m.get("bodies", [])]
        inter = None
        if len(names) > 1:
            try:
                inter = await self.sc.command("inspect.interference", {"bodies": names})
            except SolidCraftError:
                inter = None
        return lint(m, inter, self.settings.build_volume)

    async def _export(self, a: dict) -> dict:
        fmt = (a.get("format") or self.settings.format).lower()
        if fmt not in FORMATS:
            raise ValueError(f"format must be one of {FORMATS}")
        report = await self._check(a.get("bodies"))
        if not report["ok"] and not a.get("force"):
            return {"exported": False, "check": report}
        d = self._dir(a["name"])
        d.mkdir(parents=True, exist_ok=True)
        stem = d.name
        design, model = d / f"{stem}.sc", d / f"{stem}.{fmt}"
        await self.sc.command("file.save_as", {"path": str(design), "overwrite": True})
        params: dict = {"path": str(model), "bodies": report["bodies"]}
        out = {"exported": True, "design": str(design), "model": str(model), "check": report}
        if fmt == "3mf":
            raw = d / f"{stem}.colors.3mf"
            await self.sc.command("file.export_3mf", {**params, "path": str(raw)})
            if a.get("multicolor") is not False and _colours(raw) >= 2:
                out["multicolor"] = make_multicolor(raw, model).to_dict()
                out["next"] = "load these filaments in this order in the slicer: " + ", ".join(
                    f"{f['filament']}={f['color']}" for f in out["multicolor"]["filaments"])
            else:
                raw.replace(model)
            raw.unlink(missing_ok=True)
        else:
            if a.get("multicolor"):
                raise ValueError("multicolor needs format 3mf (STL and OBJ carry no filament assignments)")
            await self.sc.command("file.export", {**params, "format": fmt, "overwrite": True})
        return out

    # -- tools -------------------------------------------------------------------------------
    async def status(self, a: dict) -> list:
        found = await self._slicers()
        return [self._text({"solidslicer": __version__, "solidcraft_cli": self.settings.solidcraft_cli,
                            "solidcraft_connected": self.sc.session is not None, "workdir": str(self.settings.workdir),
                            "slicer": self.settings.slicer or "system (the OS default app for the file type)",
                            "format": self.settings.format, "build_volume": self.settings.build_volume,
                            "slicers_found": found, "config_file": str(config_path())})]

    async def _slicers(self) -> list:
        try:
            return (await self.sc.command("file.slicers", {})).get("slicers", [])
        except SolidCraftError:
            return []

    async def list_slicers(self, a: dict) -> list:
        return [self._text({"slicers": await self._slicers()})]

    async def check_printability(self, a: dict) -> list:
        return [self._text(await self._check(a.get("bodies")))]

    async def export_model(self, a: dict) -> list:
        return [self._text(await self._export(a))]

    async def send_to_slicer(self, a: dict) -> list:
        if a.get("design_path"):
            await self.sc.command("doc.open", {"path": str(Path(a["design_path"]).expanduser()), "new_tab": True})
        out = await self._export(a)
        if not out["exported"]:
            return [self._text({**out, "sent": False, "reason": "the design failed check_printability"})]
        slicer = a.get("slicer") or self.settings.slicer
        model = Path(out["model"])
        if not slicer or slicer.lower() == "system":
            open_with_system(model)
            out.update(sent=True, slicer="system default app for ." + model.suffix.lstrip("."))
        else:
            entry = _find_slicer(await self._slicers(), slicer)
            if entry and open_with_app(entry, model):
                out.update(sent=True, slicer=entry["name"])
            else:
                # A custom slicer SolidCraft starts its own way; it exports the design itself.
                res = await self.sc.command("file.send_to_slicer", {"slicer": slicer, "bodies": out["check"]["bodies"]})
                out.update(sent=True, slicer=slicer, slicer_reply=res,
                           note="sent through SolidCraft's own export: colours are not assigned to filaments")
        return [self._text(out)]


def build_server(app: App) -> Server:
    handlers = {"solidslicer_status": app.status, "list_slicers": app.list_slicers,
                "check_printability": app.check_printability, "export_model": app.export_model,
                "send_to_slicer": app.send_to_slicer}

    async def list_tools(ctx, params):
        upstream = [t for t in app.sc.tools if t.name not in OWN_NAMES and t.name != "pending"]
        return types.ListToolsResult(tools=[*OWN_TOOLS, *upstream])

    async def call_tool(ctx, params):
        name, args = params.name, params.arguments or {}
        try:
            if name in handlers:
                return types.CallToolResult(content=await handlers[name](args))
            return await app.sc.call(name, args)  # SolidCraft's own tools, passed through
        except (SolidCraftError, ValueError, KeyError, OSError) as e:
            return types.CallToolResult(content=[types.TextContent(type="text", text=f"{type(e).__name__}: {e}")], is_error=True)

    @asynccontextmanager
    async def lifespan(server):
        try:
            await app.sc.start()
        except SolidCraftError as e:
            print(f"solidslicer: {e}", file=sys.stderr)
        try:
            yield {}
        finally:
            await app.sc.stop()

    return Server("solidslicer", version=__version__, instructions=INSTRUCTIONS, lifespan=lifespan,
                  on_list_tools=list_tools, on_call_tool=call_tool)


async def serve() -> None:
    server = build_server(App())
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())
