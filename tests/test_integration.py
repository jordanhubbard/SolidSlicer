# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Jordan Hubbard
"""End to end through a real MCP client and a headless SolidCraft (`pytest -m integration`).

Never opens a slicer or touches an open SolidCraft window.
"""

import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from solidslicer.config import find_solidcraft_cli

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not find_solidcraft_cli(), reason="SolidCraft required")]


def _json(res):
    assert not res.is_error, res.content
    return json.loads(next(c.text for c in res.content if c.type == "text"))


@pytest.mark.asyncio
async def test_design_check_export(tmp_path):
    env = {**os.environ, "SOLIDSLICER_WORKDIR": str(tmp_path), "SOLIDSLICER_SOLIDCRAFT_MODE": "headless",
           "SOLIDSLICER_CONFIG": str(tmp_path / "none.toml")}
    params = StdioServerParameters(command=sys.executable, args=["-m", "solidslicer.cli", "mcp"], env=env)
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        names = {t.name for t in (await s.list_tools()).tools}
        assert {"send_to_slicer", "export_model", "check_printability", "call_command", "screenshot"} <= names
        assert not names & {"slice", "make_and_print", "upload_to_printer"}

        assert not (await s.call_tool("call_command", {"id": "solid.box", "params": {"length": 30, "width": 20, "height": 10}})).is_error
        ok = _json(await s.call_tool("check_printability", {}))
        assert ok["ok"] and ok["size_mm"] == [30, 20, 10]

        stl = _json(await s.call_tool("export_model", {"name": "box", "format": "stl"}))
        assert stl["exported"] and os.path.getsize(stl["model"]) > 0 and os.path.exists(stl["design"])

        await s.call_tool("call_command", {"id": "solid.box", "params": {"length": 10, "width": 10, "height": 10,
                                                                        "corner": [10, 5, 0], "body_name": "Extra"}})
        bad = _json(await s.call_tool("export_model", {"name": "overlap"}))
        assert bad["exported"] is False and any("overlap" in e for e in bad["check"]["errors"])
        only = _json(await s.call_tool("export_model", {"name": "only", "bodies": ["Body1"]}))
        assert only["exported"] and only["model"].endswith(".3mf")

        # Colours become filaments: the box red, its top face white.
        await s.call_tool("call_command", {"id": "appearance.assign", "params": {"bodies": ["Body1"], "color": "#d02020"}})
        await s.call_tool("call_command", {"id": "appearance.assign", "params": {"body": "Body1", "faces": [[15, 10, 10]], "color": "#ffffff"}})
        mc = _json(await s.call_tool("export_model", {"name": "two-colour", "bodies": ["Body1"]}))
        assert [f["color"] for f in mc["multicolor"]["filaments"]] == ["#D02020", "#FFFFFF"]
        import zipfile
        xml = zipfile.ZipFile(mc["model"]).read("3D/3dmodel.model").decode()
        assert 'paint_color="8"' in xml and "slic3rpe:mmu_segmentation" in xml

        slicers = _json(await s.call_tool("list_slicers", {}))
        assert isinstance(slicers["slicers"], list)
