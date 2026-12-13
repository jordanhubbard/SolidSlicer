# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Jordan Hubbard
"""Multi-colour 3MF: turn SolidCraft's colours into filament assignments slicers understand.

SolidCraft writes colours the standard way (3MF base materials on objects and triangles). Slicers
ignore those for printing; multi-material slicers read per-triangle *painting* instead:
`paint_color` (Bambu Studio, OrcaSlicer) and `slic3rpe:mmu_segmentation` (PrusaSlicer). Both
use PrusaSlicer's TriangleSelector encoding, so one code per triangle serves all of them.

Distinct colours become filaments 1..N, largest area first. Several objects are merged into one,
so the parts stay where they are relative to each other (a slicer arranges objects separately).
"""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
SLIC3RPE = "http://schemas.slic3r.org/3mf/2017/06"
MODEL = "3D/3dmodel.model"
MAX_FILAMENTS = 16


def paint_code(filament: int) -> str:
    """TriangleSelector encoding of an unsplit triangle painted with `filament` (1-based).

    Bits per triangle: 2 bits split-sides (0), then the state: 2 bits for states 1-2, or the
    marker 0b11 plus 4 bits of (state - 3) for states 3-16. Nibbles are written last-first.
    """
    if not 1 <= filament <= MAX_FILAMENTS:
        raise ValueError(f"filament must be 1..{MAX_FILAMENTS}")
    if filament < 3:
        return format(filament << 2, "X")
    return format(filament - 3, "X") + "C"


@dataclass
class Result:
    filaments: list[dict] = field(default_factory=list)  # [{filament, color, share}]
    triangles: int = 0
    objects_merged: int = 1

    def to_dict(self) -> dict:
        return {"filaments": self.filaments, "triangles": self.triangles, "objects_merged": self.objects_merged}


def _area(v, a, b, c) -> float:
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = v[a], v[b], v[c]
    ux, uy, uz, wx, wy, wz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
    return 0.5 * ((uy * wz - uz * wy) ** 2 + (uz * wx - ux * wz) ** 2 + (ux * wy - uy * wx) ** 2) ** 0.5


def make_multicolor(src: Path, dst: Path, order: list[str] | None = None) -> Result:
    """Write `dst`: `src` with every triangle painted by its colour's filament.

    `order` optionally fixes the filament order by colour (#RRGGBB); others follow by area.
    """
    with zipfile.ZipFile(src) as z:
        entries = {n: z.read(n) for n in z.namelist()}
    if MODEL not in entries:
        raise ValueError(f"{src.name}: no {MODEL}")
    q = lambda tag: f"{{{CORE}}}{tag}"
    root = ET.fromstring(entries[MODEL])
    res_el = root.find(q("resources"))
    mats: dict[str, list[str]] = {}
    for bm in res_el.findall(q("basematerials")):
        mats[bm.get("id")] = [(b.get("displaycolor") or "#B3B3B3")[:7].upper() for b in bm.findall(q("base"))]
    if not mats:
        raise ValueError("the model has no colours: assign them in SolidCraft (appearance.assign) first")

    def colour(pid, idx, default):
        try:
            return mats[pid][int(idx)]
        except (KeyError, ValueError, IndexError, TypeError):
            return default

    mesh_objects = [o for o in res_el.findall(q("object")) if o.find(q("mesh")) is not None]
    if not mesh_objects:
        raise ValueError("no mesh objects to paint")

    # Collect every triangle (merged into one mesh) with its colour.
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int, str]] = []
    for o in mesh_objects:
        own = colour(o.get("pid"), o.get("pindex"), "#B3B3B3")
        m = o.find(q("mesh"))
        base = len(verts)
        verts += [(float(v.get("x")), float(v.get("y")), float(v.get("z"))) for v in m.find(q("vertices"))]
        for t in m.find(q("triangles")):
            c = colour(t.get("pid") or o.get("pid"), t.get("p1"), own) if t.get("p1") is not None else own
            tris.append((base + int(t.get("v1")), base + int(t.get("v2")), base + int(t.get("v3")), c))

    area: dict[str, float] = {}
    for a, b, c, col in tris:
        area[col] = area.get(col, 0.0) + _area(verts, a, b, c)
    ranked = [c.upper() for c in (order or []) if c.upper() in area]
    ranked += sorted((c for c in area if c not in ranked), key=lambda c: -area[c])
    if len(ranked) > MAX_FILAMENTS:
        raise ValueError(f"{len(ranked)} colours; at most {MAX_FILAMENTS} filaments")
    filament = {c: i + 1 for i, c in enumerate(ranked)}

    # Rebuild the model: one object, one mesh, every triangle painted; one build item.
    for o in mesh_objects:
        res_el.remove(o)
    for o in res_el.findall(q("object")):  # component objects referring to the removed meshes
        res_el.remove(o)
    first_id = max([int(e.get("id")) for e in res_el if e.get("id", "").isdigit()] + [1]) + 1
    obj = ET.SubElement(res_el, q("object"), {"id": str(first_id), "type": "model", "name": mesh_objects[0].get("name") or "model"})
    if len(mats) == 1:
        pid = next(iter(mats))
        obj.set("pid", pid)
        obj.set("pindex", str(mats[pid].index(ranked[0])) if ranked[0] in mats[pid] else "0")
    mesh = ET.SubElement(obj, q("mesh"))
    ve = ET.SubElement(mesh, q("vertices"))
    for x, y, z in verts:
        ET.SubElement(ve, q("vertex"), {"x": repr(x), "y": repr(y), "z": repr(z)})
    te = ET.SubElement(mesh, q("triangles"))
    colour_index = {c: (pid, str(i)) for pid, cs in mats.items() for i, c in enumerate(cs)}
    for a, b, c, col in tris:
        code = paint_code(filament[col])
        attrs = {"v1": str(a), "v2": str(b), "v3": str(c), "paint_color": code, f"{{{SLIC3RPE}}}mmu_segmentation": code}
        if col in colour_index:
            attrs["pid"], attrs["p1"] = colour_index[col]
        ET.SubElement(te, q("triangle"), attrs)
    build = root.find(q("build"))
    for item in list(build):
        build.remove(item)
    ET.SubElement(build, q("item"), {"objectid": str(first_id)})

    ET.register_namespace("", CORE)
    ET.register_namespace("slic3rpe", SLIC3RPE)
    body = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    total = sum(area.values()) or 1.0
    result = Result([{"filament": filament[c], "color": c, "share": round(area[c] / total, 3)} for c in ranked],
                    len(tris), len(mesh_objects))
    entries[MODEL] = body
    entries["Metadata/solidslicer_filaments.json"] = json.dumps(result.to_dict(), indent=2).encode()
    ct = entries.get("[Content_Types].xml", b"").decode()
    if ct and 'Extension="json"' not in ct:  # every part's extension must be declared (OPC)
        entries["[Content_Types].xml"] = ct.replace(
            "</Types>", '<Default Extension="json" ContentType="application/json"/></Types>').encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    dst.write_bytes(buf.getvalue())
    return result
