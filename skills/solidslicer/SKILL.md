---
name: solidslicer
description: Design a 3D-printable part in SolidCraft, preview it, critique printability, and hand it to the user's slicer. Use when the user wants to make or print a physical object.
---

1. Clarify size, purpose, material and tolerances if missing. Work in millimetres.
2. Model with `call_command`/`batch`. Aim for ONE solid body (join parts with `solid.combine`; remove construction bodies). Put the largest flat face on Z=0. `solid.scale` makes ellipsoids and organic shapes; a revolved spline profile gives smooth heads and handles.
3. `screenshot` and `measure`. Check: walls >= 1.2 mm, overhangs <= 45 degrees or note they need support, holes +0.2 mm clearance.
4. Show the user the picture and suggest improvements. Apply the ones they accept.
5. `check_printability`; fix every error it reports.
6. `send_to_slicer` (or `export_model` for just a file). The user picks printer, material and supports, slices and prints in their slicer. Do not claim print times or support settings: the slicer decides those.
