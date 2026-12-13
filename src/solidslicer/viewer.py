"""Open files in PrusaSlicer, keeping a single G-code viewer for SolidSlicer's output."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path


def stale_viewers(ps_output: str, workdir: Path) -> list[int]:
    """PIDs of PrusaSlicer G-code viewers showing a file inside `workdir` (from `ps -axo pid=,command=`).

    Only viewers of SolidSlicer's own output qualify; anything else the user opened is left alone.
    """
    pids = []
    root = str(workdir.resolve())
    for line in ps_output.splitlines():
        pid, _, cmd = line.strip().partition(" ")
        if "--gcodeviewer" in cmd and f"{root}{os.sep}" in cmd and pid.isdigit():
            pids.append(int(pid))
    return pids


def close_stale_viewers(workdir: Path) -> list[int]:
    if sys.platform == "win32":
        return []
    try:
        ps = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    closed = []
    for pid in stale_viewers(ps, workdir):
        try:
            os.kill(pid, signal.SIGTERM)
            closed.append(pid)
        except OSError:
            pass
    return closed


def open_in_prusaslicer(prusaslicer: str | None, path: Path, workdir: Path, replace: bool = True) -> dict:
    if not prusaslicer:
        raise ValueError("PrusaSlicer not found")
    if path.suffix.lower() in (".gcode", ".bgcode", ".gco", ".g"):
        closed = close_stale_viewers(workdir) if replace else []
        subprocess.Popen([prusaslicer, "--gcodeviewer", str(path)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"opened": str(path), "in": "G-code viewer", "closed_previous_viewers": closed}
    if sys.platform == "darwin" and "/Contents/MacOS/" in prusaslicer:
        # Hand the file to the running PrusaSlicer window instead of starting a second app.
        subprocess.Popen(["open", "-a", prusaslicer.split("/Contents/MacOS/")[0], str(path)])
    else:
        subprocess.Popen([prusaslicer, str(path)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"opened": str(path), "in": "PrusaSlicer"}
