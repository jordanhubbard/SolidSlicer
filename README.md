# SolidSlicer

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Let an AI agent **design a printable part, look at it, refine it with you, and hand it to your slicer**.

SolidSlicer is an [MCP](https://modelcontextprotocol.io) server on top of [SolidCraft](https://github.com/tangency-labs/solidcraft), the open-source parametric CAD with a built-in MCP server. It re-exposes SolidCraft's modelling tools unchanged and adds a printability check and the hand-off to a slicer.

It deliberately stops at the model file. Printer profiles, materials, supports, slicing and printing belong to your slicer (PrusaSlicer, OrcaSlicer, Bambu Studio, Cura, ...), which already does them well. So SolidSlicer works with any slicer and needs no slicer configuration.

```
 agent (Claude Code, Codex, ...) ──MCP──> solidslicer ──MCP──> SolidCraft  (model, screenshot, measure, check, export)
                                              │
                                              └──> 3MF / STL / OBJ ──> your slicer  (profiles, supports, slice, print)
```

## Install

Prerequisite: SolidCraft (it provides `solidcraft-cli`). Then register SolidSlicer **instead of** SolidCraft's own MCP server: it already includes SolidCraft's tools, and with both an agent can model in one session and export from another.

```sh
claude mcp add --scope user solidslicer -- uvx --from git+https://github.com/jordanhubbard/SolidSlicer solidslicer mcp
```

`--scope user` makes it available in every directory; the default (`local`) would tie it to the project you ran the command in.

Codex: `codex mcp add solidslicer -- uvx --from git+https://github.com/jordanhubbard/SolidSlicer solidslicer mcp`, or in `~/.codex/config.toml`:

```toml
[mcp_servers.solidslicer]
command = "uvx"
args = ["--from", "git+https://github.com/jordanhubbard/SolidSlicer", "solidslicer", "mcp"]
startup_timeout_sec = 60                  # the first uvx run fetches and builds the package
default_tools_approval_mode = "approve"   # needed for `codex exec`: otherwise every modelling call is rejected
```

If the SolidCraft desktop app is open with **Preferences → Assistant → Agents through MCP** enabled, the agent models inside that window and you watch it work. Otherwise a headless session is used. Force headless with `SOLIDSLICER_SOLIDCRAFT_MODE=headless`.

## Tools

| Tool | Purpose |
|---|---|
| SolidCraft tools (`find_commands`, `call_command`, `batch`, `measure`, `inspect_design`, `screenshot`, ...) | Model the part and look at it |
| `check_printability` | Refuses overlapping or open (non-watertight) bodies, reports size, and checks the build volume if configured |
| `export_model` | Checks, saves the design (`.sc`), and writes a 3MF, STL or OBJ into the working folder |
| `send_to_slicer` | Same as `export_model`, then opens the model in your slicer, where you slice and print |
| Multi-colour | Colour bodies or faces with SolidCraft's `appearance.assign`; a 3MF export then gives each colour its own filament (see below) |
| `list_slicers`, `solidslicer_status` | Slicers SolidCraft found on this machine, and diagnostics |

The checks matter because slicers differ in what they tolerate, and some crash on bad input: PrusaSlicer 2.9's CLI segfaults on overlapping objects. Catching problems in the model keeps them away from every slicer.

## Multi-colour printing

Give parts colours in SolidCraft (`appearance.assign` on bodies or individual faces). When a design has two or more colours, the 3MF that `export_model` and `send_to_slicer` write assigns every triangle its colour's filament. The colour covering the most area becomes filament 1, and the reply lists which filament is which colour. Multi-material slicers read that as painting: `paint_color` for Bambu Studio and OrcaSlicer, `slic3rpe:mmu_segmentation` for PrusaSlicer (both use the same encoding). Several coloured bodies are merged into one object, so they stay in place relative to each other. Pass `multicolor: false` to export colours without filament assignments.

The 3MF does not set the slicer's filament colours: slicers take those only from complete projects of their own (a partial Bambu project settings file crashes Bambu Studio 2.9). Instead the file keeps its colours as standard 3MF materials, and Bambu Studio offers a dialog on opening it to match each colour to a loaded filament. In other slicers, set the filament colours in the order the reply lists. OrcaSlicer does not read 3MF colours yet ([OrcaSlicer#14924](https://github.com/OrcaSlicer/OrcaSlicer/issues/14924)).

Verified by re-saving a four-colour model through Bambu Studio 2.9 (all painting kept) and slicing it with PrusaSlicer 2.9 on an MMU3 printer (each colour printed by its own filament).

## Configuration (optional)

`~/.config/solidslicer/config.toml`:

```toml
workdir = "~/SolidSlicer"          # where designs and models are written
slicer = "system"                  # "system" (default): open with the app the OS associates with the file type;
                                   # or a slicer id/name from list_slicers, e.g. "prusa", "bambu", or a custom
                                   # slicer added in SolidCraft's Send to Slicer preferences
format = "3mf"                     # 3mf (default), stl or obj
build_volume = [250, 220, 270]     # optional: refuse parts that cannot fit (mm)
```

With `slicer = "system"`, choose the default app with Finder → Get Info → *Open with* → *Change All* (macOS), `xdg-mime default` (Linux), or *Open with → Always* (Windows).

## Development

```sh
uv sync && uv run pytest                 # unit tests
uv run pytest -m integration             # end to end against a headless SolidCraft
```

Version 0.1.0 (tag `v0.1.0`) also sliced with the PrusaSlicer CLI and uploaded to PrusaLink, OctoPrint and Moonraker. That was removed in 0.2.0 so the slicer stays the user's choice.

Inspect generated parts before printing.

## License

SolidSlicer is released under the [MIT License](LICENSE). That covers everything in this repository: the source code, tests, the agent skill in `skills/`, and the documentation. Each source file carries an `SPDX-License-Identifier: MIT` header.

SolidSlicer runs [SolidCraft](https://github.com/tangency-labs/solidcraft) and your slicer as separate programs and includes none of their code. SolidCraft is MIT OR Apache-2.0 (its name and artwork are licensed separately), and each slicer keeps its own licence (for example PrusaSlicer, Bambu Studio and OrcaSlicer are AGPL-3.0).
