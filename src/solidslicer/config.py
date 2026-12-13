"""Locating the tools and reading the user's SolidSlicer configuration."""

from __future__ import annotations

import glob
import os
import shutil
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    return Path(os.environ.get("SOLIDSLICER_CONFIG") or Path(base) / "solidslicer" / "config.toml")


def find_prusaslicer() -> str | None:
    """The PrusaSlicer executable: $SOLIDSLICER_PRUSASLICER, then the usual install places."""
    env = os.environ.get("SOLIDSLICER_PRUSASLICER")
    if env:
        return env if Path(env).exists() else None
    candidates: list[str] = []
    if sys.platform == "darwin":
        for root in ("/Applications", str(Path.home() / "Applications")):
            candidates += glob.glob(f"{root}/PrusaSlicer.app/Contents/MacOS/PrusaSlicer")
            candidates += glob.glob(f"{root}/*/PrusaSlicer.app/Contents/MacOS/PrusaSlicer")
    elif sys.platform == "win32":
        for root in filter(None, (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"))):
            candidates += glob.glob(f"{root}/Prusa3D/PrusaSlicer*/prusa-slicer-console.exe")
    for name in ("prusa-slicer", "PrusaSlicer", "prusa-slicer-console"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    return next((c for c in candidates if Path(c).exists()), None)


def find_solidcraft_cli() -> str | None:
    env = os.environ.get("SOLIDSLICER_SOLIDCRAFT_CLI") or os.environ.get("SOLIDCRAFT_CLI")
    if env:
        return env if Path(env).exists() else None
    found = shutil.which("solidcraft-cli")
    if found:
        return found
    for c in ("/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli",):
        if Path(c).exists():
            return c
    return None


def prusaslicer_datadir() -> Path:
    env = os.environ.get("SOLIDSLICER_PRUSASLICER_DATADIR")
    if env:
        return Path(env)
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/PrusaSlicer"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", str(Path.home()))) / "PrusaSlicer"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "PrusaSlicer"


def _read_secret(path: str | None) -> str:
    """A credential kept in its own file (e.g. chmod 600), so it never sits in the config or a chat."""
    if not path:
        return ""
    p = Path(os.path.expanduser(path))
    return p.read_text().strip() if p.exists() else ""


@dataclass
class PrinterHost:
    name: str
    type: str  # prusalink | octoprint | moonraker
    url: str
    api_key: str = ""
    username: str = ""
    password: str = ""
    storage: str = "usb"  # PrusaLink storage name

    @classmethod
    def from_table(cls, name: str, t: dict) -> "PrinterHost":
        key = t.get("api_key") or os.environ.get(t.get("api_key_env", ""), "") or _read_secret(t.get("api_key_file"))
        pw = t.get("password") or os.environ.get(t.get("password_env", ""), "") or _read_secret(t.get("password_file"))
        return cls(name, str(t["type"]).lower(), str(t["url"]).rstrip("/"), key,
                   t.get("username", ""), pw, t.get("storage", "usb"))


LAN_HOST_TYPES = {"prusalink": "prusalink", "octoprint": "octoprint"}


def physical_printers(datadir: Path) -> dict[str, dict]:
    """PrusaSlicer's physical printers (name, host type, bound preset). Credentials are not read here."""
    out: dict[str, dict] = {}
    for f in sorted((datadir / "physical_printer").glob("*.ini")):
        kv = {}
        for line in f.read_text(errors="replace").splitlines():
            k, sep, v = line.partition("=")
            if sep and not line.startswith("#") and k.strip() in ("host_type", "preset_name", "print_host"):
                kv[k.strip()] = v.strip()
        out[f.stem] = {"host_type": kv.get("host_type", ""), "preset": kv.get("preset_name", ""),
                       "print_host": kv.get("print_host", ""), "file": str(f)}
    return out


def host_from_physical(datadir: Path, name: str) -> PrinterHost | None:
    """A direct-upload host built from a PrusaSlicer physical printer (LAN types only), or None.

    Read on demand, only when the user asks to upload; credentials never leave this process.
    """
    f = datadir / "physical_printer" / f"{name}.ini"
    if not f.exists():
        return None
    kv = {}
    for line in f.read_text(errors="replace").splitlines():
        k, sep, v = line.partition("=")
        if sep and not line.startswith("#"):
            kv[k.strip()] = v.strip()
    typ = LAN_HOST_TYPES.get(kv.get("host_type", ""))
    if not typ or not kv.get("print_host"):
        return None
    url = kv["print_host"]
    if not url.startswith("http"):
        url = "http://" + url
    return PrinterHost(name, typ, url.rstrip("/"), kv.get("printhost_apikey", ""),
                       kv.get("printhost_user", ""), kv.get("printhost_password", ""))


@dataclass
class Settings:
    workdir: Path
    prusaslicer: str | None
    solidcraft_cli: str | None
    datadir: Path
    default_presets: dict[str, str] = field(default_factory=dict)  # printer/print/filament
    printers: dict[str, PrinterHost] = field(default_factory=dict)
    default_printer: str | None = None

    def host(self, name: str | None) -> PrinterHost:
        """A host we can upload to directly, or ValueError saying how to get one."""
        phys = physical_printers(self.datadir)
        name = name or self.default_printer or (next(iter(phys)) if len(phys) == 1 else None)
        if name in self.printers:
            return self.printers[name]
        if name in phys:
            h = host_from_physical(self.datadir, name)
            if h:
                return h
            raise ValueError(f"{name!r} is a {phys[name]['host_type']} printer in PrusaSlicer; that service "
                             "cannot be uploaded to from outside the app (its login lives in PrusaSlicer). "
                             "Use open_in_prusaslicer and press Send there")
        have = ", ".join([*self.printers, *phys]) or "none"
        raise ValueError(f"no print host {name!r} (known: {have}); add [printers.NAME] to {config_path()}")


def load_settings() -> Settings:
    raw: dict = {}
    p = config_path()
    if p.exists():
        raw = tomllib.loads(p.read_text())
    workdir = Path(os.path.expanduser(raw.get("workdir") or os.environ.get("SOLIDSLICER_WORKDIR") or "~/SolidSlicer"))
    printers = {n: PrinterHost.from_table(n, t) for n, t in (raw.get("printers") or {}).items()}
    default = raw.get("default_printer") or (next(iter(printers)) if len(printers) == 1 else None)
    return Settings(
        workdir=workdir.resolve(),
        prusaslicer=find_prusaslicer(),
        solidcraft_cli=find_solidcraft_cli(),
        datadir=prusaslicer_datadir(),
        default_presets=dict(raw.get("defaults") or {}),
        printers=printers,
        default_printer=default,
    )
