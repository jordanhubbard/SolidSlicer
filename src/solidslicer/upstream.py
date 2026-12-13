"""A client to SolidCraft's own MCP server (`solidcraft-cli mcp`), so one SolidSlicer server can
both re-expose SolidCraft's modelling tools and call its export commands itself."""

from __future__ import annotations

import json
import os
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import Settings


class SolidCraftError(RuntimeError):
    pass


class SolidCraft:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._stack = AsyncExitStack()
        self.session: ClientSession | None = None
        self.tools: list = []

    async def start(self) -> None:
        cli = self.settings.solidcraft_cli
        if not cli:
            raise SolidCraftError("solidcraft-cli not found; install SolidCraft or set SOLIDSLICER_SOLIDCRAFT_CLI")
        self.settings.workdir.mkdir(parents=True, exist_ok=True)
        # Default `mcp` mode: bridges to the running SolidCraft app (so the user watches the model
        # being built) and falls back to a headless session when no app is running.
        # SOLIDSLICER_SOLIDCRAFT_MODE=headless never touches an open SolidCraft window (tests, CI).
        mode = os.environ.get("SOLIDSLICER_SOLIDCRAFT_MODE", "auto")
        args = ["mcp", "--allow-path", str(self.settings.workdir), *(["--headless"] if mode == "headless" else [])]
        params = StdioServerParameters(command=cli, args=args)
        read, write = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        self.tools = (await self.session.list_tools()).tools

    async def stop(self) -> None:
        await self._stack.aclose()

    async def call(self, name: str, arguments: dict | None = None):
        if not self.session:
            raise SolidCraftError("SolidCraft is not connected")
        return await self.session.call_tool(name, arguments or {})

    async def command(self, command_id: str, params: dict | None = None) -> dict:
        """Run one SolidCraft command and return its JSON reply."""
        res = await self.call("call_command", {"id": command_id, "params": params or {}})
        text = "".join(c.text for c in res.content if getattr(c, "type", "") == "text")
        if res.is_error:
            raise SolidCraftError(f"{command_id}: {text[:400]}")
        try:
            return json.loads(text)
        except ValueError:
            return {"text": text}

    async def export_for_print(self, out_dir: Path, name: str, bodies: list[str] | None = None) -> dict:
        """Save the design (.sc) and export a 3MF of it for the slicer."""
        out_dir.mkdir(parents=True, exist_ok=True)
        sc, model = out_dir / f"{name}.sc", out_dir / f"{name}.3mf"
        await self.command("file.save_as", {"path": str(sc), "overwrite": True})
        params: dict = {"path": str(model)}
        if bodies:
            params["bodies"] = bodies
        await self.command("file.export_3mf", params)
        return {"design": str(sc), "model": str(model)}
