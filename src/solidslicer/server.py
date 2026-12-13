"""The SolidSlicer MCP server.

One server for the agent: it re-exposes SolidCraft's modelling tools (find_commands, call_command,
batch, measure, inspect_design, screenshot, ...) unchanged, and adds slicing and printing tools on
top, so "model -> preview -> slice -> print" is a single conversation.
"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from . import __version__, hosts
from .config import Settings, config_path, load_settings, physical_printers
from .presets import KINDS, PresetLibrary
from .slicer import SliceError, choose_presets, model_info, slice_model
from .upstream import SolidCraft, SolidCraftError
from .viewer import open_in_prusaslicer

INSTRUCTIONS = """\
SolidSlicer: design printable parts in SolidCraft, preview, slice with PrusaSlicer, print.

Workflow:
1. Model with SolidCraft's tools (find_commands / call_command / batch). Millimetres.
2. Look: call `screenshot`, and `measure` for size/volume. Critique for printability (overhangs >45 degrees,
   walls thinner than ~1.2 mm, flat face to lay on the bed, fit tolerances) and propose changes to the user.
3. `slice` exports the current design and slices it with the user's PrusaSlicer presets; it returns time,
   filament, bed-fit and the slicer's own preview image. Iterate steps 1-3 until the user is happy.
4. `make_and_print` does save + export + slice + upload in one step. It only queues the file on the printer;
   pass start_print=true ONLY after the user has seen the preview and explicitly asked to start the print.
Prusa Connect printers cannot be uploaded to from outside PrusaSlicer: use `open_in_prusaslicer` instead.
"""

_PRESETS = {
    "printer_preset": {"type": "string", "description": "PrusaSlicer printer preset (default: the one selected in PrusaSlicer)"},
    "print_preset": {"type": "string", "description": "print settings preset"},
    "filament_preset": {"type": "string", "description": "filament preset"},
    "bodies": {"type": "array", "items": {"type": "string"}, "description": "bodies to print (default: every body; leave out construction/tool bodies)"},
    "overrides": {"type": "object", "description": "PrusaSlicer options to override, e.g. {\"layer_height\": 0.15, \"fill_density\": \"25%\", \"support_material\": true, \"support_material_auto\": true}"},
}


def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


OWN_TOOLS = [
    types.Tool(name="solidslicer_status", description="Which tools were found, the selected presets, configured printers and the working folder.",
               input_schema=_schema({})),
    types.Tool(name="list_presets", description="List PrusaSlicer printer/print/filament presets, optionally filtered by a substring.",
               input_schema=_schema({"kind": {"type": "string", "enum": list(KINDS)}, "query": {"type": "string"}}, ["kind"])),
    types.Tool(name="export_for_print", description="Save the current SolidCraft design (.sc) and export a 3MF of it into the working folder.",
               input_schema=_schema({"name": {"type": "string", "description": "file name stem"},
                                     "bodies": {"type": "array", "items": {"type": "string"}, "description": "bodies to export (default all)"}}, ["name"])),
    types.Tool(name="slice", description="Slice the current design (exported first) or a given model file with PrusaSlicer. Returns print time, filament use, "
               "whether it fits the bed, whether support material was generated, warnings and PrusaSlicer's preview image. "
               "Refuses overlapping bodies. Never prints.",
               input_schema=_schema({"name": {"type": "string", "description": "file name stem for the current design"},
                                     "model_path": {"type": "string", "description": "slice this existing 3MF/STL/OBJ/STEP instead of the current design"},
                                     **_PRESETS}, [])),
    types.Tool(name="open_in_prusaslicer", description="Open a model or project in PrusaSlicer, or G-code in its viewer (replacing the previous SolidSlicer viewer), so the user can inspect it and send it to Prusa Connect.",
               input_schema=_schema({"path": {"type": "string"},
                                     "replace": {"type": "boolean", "default": True,
                                                 "description": "false keeps earlier SolidSlicer G-code viewers open, to compare side by side"}}, ["path"])),
    types.Tool(name="upload_to_printer", description="Upload sliced G-code to a PrusaLink/OctoPrint/Moonraker printer. Queues the file; starts it only with start_print=true.",
               input_schema=_schema({"gcode_path": {"type": "string"}, "printer": {"type": "string"},
                                     "start_print": {"type": "boolean", "default": False}}, ["gcode_path"])),
    types.Tool(name="make_and_print", description="One step: save design, export 3MF, slice, upload to the printer. Queues only; "
               "start_print=true begins a physical print and needs the user's explicit go-ahead after they saw the preview.",
               input_schema=_schema({"name": {"type": "string"}, "printer": {"type": "string"},
                                     "start_print": {"type": "boolean", "default": False}, **_PRESETS}, ["name"])),
]
OWN_NAMES = {t.name for t in OWN_TOOLS}


class App:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or load_settings()
        self.sc = SolidCraft(self.settings)

    # -- helpers -----------------------------------------------------------------------------
    def _lib(self) -> PresetLibrary:
        return PresetLibrary(self.settings.datadir)

    def _presets(self, a: dict) -> dict[str, str]:
        return choose_presets(self.settings, self._lib(), {k: a.get(f"{k}_preset") for k in KINDS})

    def _dir(self, name: str) -> Path:
        stem = "".join(c if c.isalnum() or c in "-_." else "_" for c in name).strip("._") or "design"
        return self.settings.workdir / stem

    @staticmethod
    def _text(obj) -> types.TextContent:
        return types.TextContent(type="text", text=json.dumps(obj, indent=2))

    @staticmethod
    def _image(path: Path | None) -> list:
        if not path or not path.exists():
            return []
        return [types.ImageContent(type="image", data=base64.b64encode(path.read_bytes()).decode(), mime_type="image/png")]

    # -- tools -------------------------------------------------------------------------------
    async def status(self, a: dict) -> list:
        s = self.settings
        lib = self._lib() if (s.datadir / "vendor").exists() else None
        selected = lib.selected() if lib else {}
        phys = physical_printers(s.datadir)
        notes = [f"physical printer {n!r} is bound to preset {p['preset']!r} but PrusaSlicer has {selected['printer']!r} selected; "
                 "slicing uses the selected preset unless you pass printer_preset"
                 for n, p in phys.items() if p["preset"] and selected.get("printer") and p["preset"] != selected["printer"]]
        return [self._text({"solidslicer": __version__, "prusaslicer": s.prusaslicer, "solidcraft_cli": s.solidcraft_cli,
                            "solidcraft_connected": self.sc.session is not None, "workdir": str(s.workdir),
                            "selected_presets": selected, "config_defaults": s.default_presets,
                            "direct_upload_hosts": list(s.printers), "prusaslicer_physical_printers": phys,
                            "notes": notes, "config_file": str(config_path())})]

    async def list_presets(self, a: dict) -> list:
        names = self._lib().names(a["kind"], a.get("query", ""))
        return [self._text({"kind": a["kind"], "count": len(names), "presets": names[:200]})]

    async def export_for_print(self, a: dict) -> list:
        return [self._text(await self.sc.export_for_print(self._dir(a["name"]), self._dir(a["name"]).name, a.get("bodies")))]

    async def _slice(self, a: dict) -> tuple[dict, Path | None]:
        out: dict = {}
        if a.get("model_path"):
            model = Path(a["model_path"]).expanduser()
        else:
            d = self._dir(a.get("name") or "design")
            await self._check_overlaps(a.get("bodies"))
            out.update(await self.sc.export_for_print(d, d.name, a.get("bodies")))
            model = Path(out["model"])
        out_dir = self._dir(a.get("name") or model.stem)
        presets = self._presets(a)
        res = await asyncio.to_thread(slice_model, self.settings, model, out_dir, presets, a.get("overrides"))
        info = await asyncio.to_thread(model_info, self.settings, model)
        out.update(res.to_dict())
        if not a.get("model_path") and not a.get("bodies"):
            try:
                m = json.loads((await self.sc.call("measure", {})).content[0].text)
                names = [b["name"] for b in m.get("bodies", [])]
                if len(names) > 1:
                    out["warnings"].append(f"{len(names)} bodies were printed as separate objects: {names}; "
                                           "pass `bodies` to print only some")
            except (ValueError, KeyError, IndexError, AttributeError):
                pass
        out["model_info"] = {k: info[k] for k in ("size_x", "size_y", "size_z", "volume", "manifold") if k in info}
        return out, res.thumbnail

    async def _check_overlaps(self, bodies: list[str] | None) -> None:
        """Refuse overlapping bodies: they print as colliding objects (and crash PrusaSlicer 2.9)."""
        if bodies is not None and len(bodies) < 2:
            return
        params = {"bodies": bodies} if bodies else {}
        try:
            res = await self.sc.command("inspect.interference", params)
        except SolidCraftError:
            return  # older SolidCraft: PrusaSlicer's own conflict check still applies
        pairs = [f"{i['a']} x {i['b']} ({i.get('volume_mm3', 0):.0f} mm3)" for i in res.get("interferences", [])]
        if pairs:
            raise ValueError("bodies overlap: " + ", ".join(pairs) + ". Join them into one body (solid.combine "
                             "operation join) or pass `bodies` to print only some; overlapping objects cannot be sliced")

    async def slice(self, a: dict) -> list:
        out, png = await self._slice(a)
        return [self._text(out), *self._image(png)]

    async def open_in_prusaslicer(self, a: dict) -> list:
        path = Path(a["path"]).expanduser()
        if not path.exists():
            raise ValueError(f"no such file: {path}")
        return [self._text(open_in_prusaslicer(self.settings.prusaslicer, path, self.settings.workdir,
                                               replace=a.get("replace", True)))]

    async def upload_to_printer(self, a: dict) -> list:
        gcode = Path(a["gcode_path"]).expanduser()
        if not gcode.exists():
            raise ValueError(f"no such file: {gcode}")
        host = self.settings.host(a.get("printer"))
        res = await asyncio.to_thread(hosts.upload, host, gcode, bool(a.get("start_print")))
        return [self._text(res)]

    async def make_and_print(self, a: dict) -> list:
        out, png = await self._slice(a)
        if out["stats"].get("fits_bed") is False:
            return [self._text({**out, "uploaded": False, "reason": "the model does not fit the print bed"}), *self._image(png)]
        try:
            host = self.settings.host(a.get("printer"))
        except ValueError as e:
            return [self._text({**out, "uploaded": False, "handoff": str(e)}), *self._image(png)]
        res = await asyncio.to_thread(hosts.upload, host, Path(out["gcode"]), bool(a.get("start_print")))
        return [self._text({**out, "uploaded": True, "upload": res}), *self._image(png)]


def build_server(app: App) -> Server:
    handlers = {"solidslicer_status": app.status, "list_presets": app.list_presets, "export_for_print": app.export_for_print,
                "slice": app.slice, "open_in_prusaslicer": app.open_in_prusaslicer,
                "upload_to_printer": app.upload_to_printer, "make_and_print": app.make_and_print}

    async def list_tools(ctx, params):
        upstream = [t for t in app.sc.tools if t.name not in OWN_NAMES and t.name != "pending"]
        return types.ListToolsResult(tools=[*OWN_TOOLS, *upstream])

    async def call_tool(ctx, params):
        name, args = params.name, params.arguments or {}
        try:
            if name in handlers:
                return types.CallToolResult(content=await handlers[name](args))
            return await app.sc.call(name, args)  # SolidCraft's own tools, passed through
        except (SliceError, hosts.HostError, SolidCraftError, ValueError, KeyError) as e:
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
