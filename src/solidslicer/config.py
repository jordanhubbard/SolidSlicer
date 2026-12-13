# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Jordan Hubbard
"""Locating SolidCraft and reading the user's SolidSlicer configuration."""

from __future__ import annotations

import os
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    return Path(os.environ.get("SOLIDSLICER_CONFIG") or Path(base) / "solidslicer" / "config.toml")


def find_solidcraft_cli() -> str | None:
    env = os.environ.get("SOLIDSLICER_SOLIDCRAFT_CLI") or os.environ.get("SOLIDCRAFT_CLI")
    if env:
        return env if Path(env).exists() else None
    found = shutil.which("solidcraft-cli")
    if found:
        return found
    app = "/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli"
    return app if Path(app).exists() else None


@dataclass
class Settings:
    workdir: Path
    solidcraft_cli: str | None
    # None or "system": open the exported file with the OS's default app for its type (the slicer the user
    # associated with .3mf/.stl/.obj). Otherwise a slicer id or name from SolidCraft's file.slicers.
    slicer: str | None = None
    format: str = "3mf"  # default export format: 3mf | stl | obj
    build_volume: tuple[float, float, float] | None = None  # optional printability check, mm


def load_settings() -> Settings:
    raw: dict = {}
    p = config_path()
    if p.exists():
        raw = tomllib.loads(p.read_text())
    workdir = Path(os.path.expanduser(raw.get("workdir") or os.environ.get("SOLIDSLICER_WORKDIR") or "~/SolidSlicer"))
    bv = raw.get("build_volume")
    return Settings(
        workdir=workdir.resolve(),
        solidcraft_cli=find_solidcraft_cli(),
        slicer=os.environ.get("SOLIDSLICER_SLICER") or raw.get("slicer"),
        build_volume=tuple(float(v) for v in bv) if bv else None,
        format=str(raw.get("format", "3mf")).lower(),
    )
