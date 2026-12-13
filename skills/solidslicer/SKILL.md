---
name: solidslicer
description: Design a 3D-printable part in SolidCraft, preview it, critique printability, slice with PrusaSlicer and queue it on the printer. Use when the user wants to make/print a physical object.
---

1. Clarify size, purpose, material, and tolerances if missing. Work in millimetres.
2. Model with `call_command`/`batch`. Orient so the largest flat face lies on Z=0 (fewer supports).
3. `screenshot` and `measure`. Check: walls >= 1.2 mm, overhangs <= 45 degrees, holes +0.2 mm clearance, fits the bed.
4. Show the user the picture and suggest improvements (fillets, chamfers on bed edges, ribs, split parts). Apply the ones they accept.
5. `slice` and report time, filament and the preview. Adjust `overrides` (layer height, infill, supports) if asked.
6. Only when the user says go: `make_and_print` with `start_print=true`. Otherwise queue without starting.
7. Prusa Connect printers: slice, then `open_in_prusaslicer` and tell the user to press Send.
