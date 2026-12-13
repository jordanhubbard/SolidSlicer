"""End to end through a real MCP client: model in SolidCraft, preview, slice, queue.

Needs PrusaSlicer and SolidCraft installed (`pytest -m integration`). SolidCraft runs headless so an
open desktop window is never touched.
"""

import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from solidslicer.config import find_prusaslicer, find_solidcraft_cli

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    not (find_prusaslicer() and find_solidcraft_cli()), reason="PrusaSlicer and SolidCraft required")]


def _text(res):
    assert not res.is_error, res.content
    return json.loads(next(c.text for c in res.content if c.type == "text"))


@pytest.mark.asyncio
async def test_model_preview_slice(tmp_path):
    env = {**os.environ, "SOLIDSLICER_WORKDIR": str(tmp_path), "SOLIDSLICER_SOLIDCRAFT_MODE": "headless"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "solidslicer.cli", "mcp"], env=env)
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        names = {t.name for t in (await s.list_tools()).tools}
        assert {"slice", "make_and_print", "call_command", "screenshot"} <= names

        box = await s.call_tool("call_command", {"id": "solid.box", "params": {"length": 30, "width": 20, "height": 10}})
        assert not box.is_error
        shot = await s.call_tool("screenshot", {})
        assert any(c.type == "image" for c in shot.content)

        res = await s.call_tool("slice", {"name": "it-box"})
        out = _text(res)
        assert out["stats"]["fits_bed"] is True and out["stats"]["layers"] > 10
        assert abs(out["model_info"]["size_x"] - 30) < 0.01
        assert any(c.type == "image" for c in res.content)  # PrusaSlicer's preview thumbnail

        assert out["stats"]["support"]["present"] is False

        # Overlapping bodies are refused before PrusaSlicer sees them (2.9 crashes on them).
        await s.call_tool("call_command", {"id": "solid.box", "params": {"length": 10, "width": 10, "height": 10,
                                                                        "corner": [10, 5, 0], "body_name": "Extra"}})
        bad = await s.call_tool("slice", {"name": "it-overlap"})
        assert bad.is_error and "bodies overlap" in bad.content[0].text
        only = _text(await s.call_tool("slice", {"name": "it-only", "bodies": ["Body1"]}))
        assert only["stats"]["fits_bed"] is True

        # No print host is configured in the test: the one-step tool must slice and say why it did not queue.
        made = _text(await s.call_tool("make_and_print", {"name": "it-box", "printer": "nonexistent", "bodies": ["Body1"]}))
        assert made["uploaded"] is False and "handoff" in made
