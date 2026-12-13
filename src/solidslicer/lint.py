# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Jordan Hubbard
"""Printability checks on a design, before any slicer sees it.

Slicers differ in what they tolerate; some crash on bad input (PrusaSlicer 2.9 segfaults on
overlapping objects). Checking the model here keeps that out of every slicer.
"""

from __future__ import annotations


def lint(measure: dict, interference: dict | None, build_volume: tuple[float, float, float] | None = None) -> dict:
    """Combine SolidCraft's `measure` and `inspect.interference` replies into a verdict.

    errors block export; warnings are reported but allowed.
    """
    errors: list[str] = []
    warnings: list[str] = []
    bodies = measure.get("bodies", [])
    if not bodies:
        errors.append("the design has no solid bodies")
    for b in bodies:
        if b.get("closed") is False:
            errors.append(f"body {b.get('name')!r} is not closed (not watertight); slicers cannot fill it reliably")
    for i in (interference or {}).get("interferences", []):
        errors.append(f"bodies {i['a']!r} and {i['b']!r} overlap ({i.get('volume_mm3', 0):.0f} mm3): join them "
                      "(solid.combine operation join) or send only some `bodies`")
    if len(bodies) > 1 and not errors:
        warnings.append(f"{len(bodies)} separate bodies will arrive in the slicer as separate objects")
    size = None
    lo, hi = _bbox(bodies)
    if lo is not None:
        size = [round(hi[k] - lo[k], 2) for k in range(3)]
        if build_volume and any(s > v for s, v in zip(sorted(size[:2]) + [size[2]], sorted(build_volume[:2]) + [build_volume[2]])):
            errors.append(f"size {size} mm exceeds the build volume {list(build_volume)} mm")
        if lo[2] < -0.01 or lo[2] > 0.01:
            warnings.append(f"the lowest point is at Z={lo[2]:.2f} mm, not on the bed (Z=0); the slicer will drop it")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "bodies": [b.get("name") for b in bodies],
            "size_mm": size, "volume_mm3": round(sum(b.get("volume_mm3", 0) for b in bodies), 1)}


def _bbox(bodies: list[dict]):
    boxes = [b["bbox"] for b in bodies if b.get("bbox")]
    if not boxes:
        return None, None
    lo = [min(b["min"][k] for b in boxes) for k in range(3)]
    hi = [max(b["max"][k] for b in boxes) for k in range(3)]
    return lo, hi
