"""Upload G-code to a printer host (PrusaLink, OctoPrint, Moonraker) and optionally start it."""

from __future__ import annotations

from pathlib import Path

import httpx

from .config import PrinterHost


class HostError(RuntimeError):
    pass


def upload(host: PrinterHost, gcode: Path, start: bool = False, remote_name: str | None = None,
           client: httpx.Client | None = None) -> dict:
    if gcode.suffix.lower() not in (".gcode", ".gco", ".g", ".bgcode"):
        raise HostError(f"refusing to upload {gcode.name}: not a G-code file")
    name = remote_name or gcode.name
    own = client is None
    client = client or httpx.Client(timeout=120)
    try:
        fn = {"prusalink": _prusalink, "octoprint": _octoprint, "moonraker": _moonraker}.get(host.type)
        if fn is None:
            raise HostError(f"unknown host type {host.type!r} (prusalink, octoprint, moonraker)")
        fn(client, host, gcode, name, start)
    except httpx.HTTPError as e:
        raise HostError(f"{host.name}: {e}") from e
    finally:
        if own:
            client.close()
    return {"printer": host.name, "type": host.type, "uploaded_as": name, "started": start}


def _check(r: httpx.Response, host: PrinterHost) -> None:
    if r.status_code >= 400:
        raise HostError(f"{host.name} answered {r.status_code}: {r.text[:300]}")


def _prusalink(c: httpx.Client, h: PrinterHost, path: Path, name: str, start: bool) -> None:
    auth = httpx.DigestAuth(h.username, h.password) if h.username else None
    headers = {"Content-Type": "application/octet-stream", "Overwrite": "?1",
               "Print-After-Upload": "?1" if start else "?0"}
    if h.api_key:
        headers["X-Api-Key"] = h.api_key
    r = c.put(f"{h.url}/api/v1/files/{h.storage}/{name}", content=path.read_bytes(), headers=headers, auth=auth)
    _check(r, h)


def _octoprint(c: httpx.Client, h: PrinterHost, path: Path, name: str, start: bool) -> None:
    r = c.post(f"{h.url}/api/files/local", headers={"X-Api-Key": h.api_key},
               files={"file": (name, path.read_bytes())}, data={"print": "true" if start else "false"})
    _check(r, h)


def _moonraker(c: httpx.Client, h: PrinterHost, path: Path, name: str, start: bool) -> None:
    headers = {"X-Api-Key": h.api_key} if h.api_key else {}
    r = c.post(f"{h.url}/server/files/upload", headers=headers,
               files={"file": (name, path.read_bytes())}, data={"print": "true" if start else "false"})
    _check(r, h)
