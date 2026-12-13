"""Run the PrusaSlicer CLI and read what came out."""

from __future__ import annotations

import base64
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings
from .presets import PresetLibrary

THUMB = "480x270"


class SliceError(RuntimeError):
    pass


@dataclass
class SliceResult:
    gcode: Path
    config: Path
    thumbnail: Path | None
    presets: dict[str, str]
    stats: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"gcode": str(self.gcode), "thumbnail": str(self.thumbnail) if self.thumbnail else None,
                "config": str(self.config), "presets": self.presets, "stats": self.stats,
                "warnings": self.warnings}


def model_info(settings: Settings, model: Path) -> dict[str, float | str]:
    """`prusa-slicer --info`: size, volume, manifold."""
    out = _run(settings, ["--info", str(model)]).stdout
    info: dict[str, float | str] = {}
    for line in out.splitlines():
        k, sep, v = line.partition("=")
        if sep:
            v = v.strip()
            try:
                info[k.strip()] = float(v)
            except ValueError:
                info[k.strip()] = v
    return info


def _run(settings: Settings, args: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    if not settings.prusaslicer:
        raise SliceError("PrusaSlicer not found; install it or set SOLIDSLICER_PRUSASLICER")
    try:
        return subprocess.run([settings.prusaslicer, *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise SliceError(f"PrusaSlicer timed out after {timeout}s") from e


def choose_presets(settings: Settings, lib: PresetLibrary, requested: dict[str, str | None]) -> dict[str, str]:
    """Explicit request, else ~/.config/solidslicer defaults, else what the PrusaSlicer GUI has selected."""
    selected = lib.selected()
    out = {}
    for kind in ("printer", "print", "filament"):
        name = requested.get(kind) or settings.default_presets.get(kind) or selected.get(kind)
        if not name:
            raise SliceError(f"no {kind} preset: pass {kind}_preset, set [defaults] in the config, or pick one in PrusaSlicer")
        out[kind] = name
    return out


def slice_model(settings: Settings, model: Path, out_dir: Path, presets: dict[str, str],
                overrides: dict | None = None, thumbnail: bool = True) -> SliceResult:
    if not model.exists():
        raise SliceError(f"model not found: {model}")
    out_dir.mkdir(parents=True, exist_ok=True)
    lib = PresetLibrary(settings.datadir)
    ov = dict(overrides or {})
    if thumbnail:
        ov.setdefault("thumbnails", THUMB)
    ov.setdefault("binary_gcode", 0)  # plain text: stats and thumbnails readable, hosts all accept it
    try:
        text = lib.flatten(presets["printer"], presets["print"], presets["filament"], ov)
    except ValueError as e:
        raise SliceError(str(e)) from e
    cfg = out_dir / f"{model.stem}.config.ini"
    cfg.write_text(text)
    gcode = out_dir / f"{model.stem}.gcode"
    gcode.unlink(missing_ok=True)
    bed = _bed(text)
    center = ["--center", f"{(min(p[0] for p in bed) + max(p[0] for p in bed)) / 2:g},"
                          f"{(min(p[1] for p in bed) + max(p[1] for p in bed)) / 2:g}"] if bed else []
    proc = _run(settings, ["--load", str(cfg), "--ignore-nonexistent-config", *center, "--export-gcode",
                           str(model), "--output", str(gcode)])
    if proc.returncode != 0 or not gcode.exists():
        raise SliceError(failure_message(proc.returncode, proc.stdout, proc.stderr))
    warnings = [l.strip() for l in (proc.stdout + proc.stderr).splitlines()
                if re.search(r"warning|error|outside|too (high|large)|collision", l, re.I)]
    stats = parse_gcode(gcode, bed)
    png = _extract_thumbnail(gcode, out_dir / f"{model.stem}.preview.png") if thumbnail else None
    if stats.get("fits_bed") is False:
        warnings.append("the sliced model extends outside the print bed")
    warnings += support_warnings(text, stats)
    return SliceResult(gcode, cfg, png, presets, stats, warnings)


def failure_message(returncode: int, stdout: str, stderr: str) -> str:
    lines = (stderr + "\n" + stdout).strip().splitlines()
    errors = [l.split("]")[-1].strip() for l in lines if "[error]" in l or l.lower().startswith("error")]
    if returncode < 0:
        msg = f"PrusaSlicer crashed (signal {-returncode})"
        if any("conflict" in e for e in errors):
            msg += ("; PrusaSlicer 2.9 crashes when printed objects overlap (" + "; ".join(errors) +
                    "): join the overlapping bodies or pass `bodies`")
        return msg
    return "PrusaSlicer failed: " + " | ".join(errors or lines[-6:])


def support_warnings(cfg_text: str, stats: dict) -> list[str]:
    cfg = dict(l.split(" = ", 1) for l in cfg_text.splitlines() if " = " in l)
    if stats.get("support", {}).get("present"):
        return []
    if cfg.get("support_material") == "1" and cfg.get("support_material_auto") == "0":
        return ["support_material is on but support_material_auto is off, so PrusaSlicer only supports painted "
                "enforcers and generated NO support; set support_material_auto=true if overhangs need it"]
    return []


def _bed(cfg_text: str) -> list[tuple[float, float]]:
    m = re.search(r"^bed_shape = (.+)$", cfg_text, re.M)
    pts = []
    for p in (m.group(1).split(",") if m else []):
        x, _, y = p.strip().partition("x")
        pts.append((float(x), float(y)))
    return pts


_NUM = r"([0-9.]+)"


def parse_gcode(path: Path, bed: list[tuple[float, float]] | None = None) -> dict:
    """Print time, material, layer count and the extents of the extruded moves."""
    stats: dict = {}
    x = y = z = 0.0
    xs: list[float] = []
    ys: list[float] = []
    zmax = 0.0
    layers = 0
    feature = ""
    relative_e = True
    e_last = 0.0
    support_mm = 0.0
    with path.open(errors="replace") as f:
        for line in f:
            if line.startswith("M83"):
                relative_e = True
            elif line.startswith("M82"):
                relative_e = False
            elif line.startswith("G92") and " E" in line:
                e_last = float(re.search(r" E(-?[0-9.]+)", line).group(1))
            if line.startswith(";"):
                if line.startswith(";TYPE:"):
                    feature = line[6:].strip()
                elif line.startswith(";LAYER_CHANGE"):
                    layers += 1
                elif m := re.match(r"; estimated printing time \(normal mode\) = (.+)", line):
                    stats["print_time"] = m.group(1).strip()
                elif m := re.match(rf"; filament used \[mm\] = {_NUM}", line):
                    stats["filament_mm"] = float(m.group(1))
                elif m := re.match(rf"; filament used \[cm3\] = {_NUM}", line):
                    stats["filament_cm3"] = float(m.group(1))
                elif m := re.match(rf"; total filament used \[g\] = {_NUM}", line):
                    stats["filament_g"] = float(m.group(1))
                elif m := re.match(rf"; total filament cost = {_NUM}", line):
                    stats["filament_cost"] = float(m.group(1))
                continue
            if line.startswith(("G1 ", "G0 ")):
                if feature.startswith("Support material") and (m := re.search(r" E(-?[0-9.]+)", line)):
                    e = float(m.group(1))
                    support_mm += max(e if relative_e else e - e_last, 0.0)
                    if not relative_e:
                        e_last = e
                elif not relative_e and (m := re.search(r" E(-?[0-9.]+)", line)):
                    e_last = float(m.group(1))
                for tok in line.split(";")[0].split()[1:]:
                    if tok[0] == "X":
                        x = float(tok[1:])
                    elif tok[0] == "Y":
                        y = float(tok[1:])
                    elif tok[0] == "Z":
                        z = float(tok[1:])
                # Only after the first layer change: the start G-code's purge line is not the model.
                if layers and " E" in line and not re.search(r" E-", line) and ("X" in line or "Y" in line):
                    xs.append(x)
                    ys.append(y)
                    zmax = max(zmax, z)
    stats["layers"] = layers
    stats["support"] = {"present": support_mm > 0, "filament_mm": round(support_mm, 1)}
    if xs:
        stats["extent_mm"] = {"x": [min(xs), max(xs)], "y": [min(ys), max(ys)], "z_max": zmax}
        if bed:
            bx, by = [p[0] for p in bed], [p[1] for p in bed]
            stats["fits_bed"] = (min(xs) >= min(bx) and max(xs) <= max(bx)
                                 and min(ys) >= min(by) and max(ys) <= max(by))
    return stats


def _extract_thumbnail(gcode: Path, dest: Path) -> Path | None:
    """The largest `; thumbnail begin WxH N` ... `; thumbnail end` PNG block PrusaSlicer embedded."""
    best: tuple[int, bytes] | None = None
    cur: list[str] | None = None
    size = 0
    with gcode.open(errors="replace") as f:
        for line in f:
            if line.startswith("; thumbnail begin"):
                m = re.match(r"; thumbnail begin (\d+)x(\d+)", line)
                size = int(m.group(1)) * int(m.group(2)) if m else 0
                cur = []
            elif line.startswith("; thumbnail end"):
                if cur is not None and (best is None or size > best[0]):
                    try:
                        best = (size, base64.b64decode("".join(cur)))
                    except ValueError:
                        pass
                cur = None
            elif cur is not None:
                cur.append(line.lstrip("; ").strip())
    if not best:
        return None
    dest.write_bytes(best[1])
    return dest
