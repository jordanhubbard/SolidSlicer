# SolidSlicer

Let an AI agent **design a part, look at it, refine it, slice it and queue it on your printer** in one conversation.

SolidSlicer is an [MCP](https://modelcontextprotocol.io) server that joins two open-source tools without modifying either:

- [SolidCraft](https://github.com/tangency-labs/solidcraft): parametric CAD with a built-in MCP server. Its modelling tools are re-exposed unchanged.
- [PrusaSlicer](https://github.com/prusa3d/PrusaSlicer): driven through its command line, using your own printer, print and filament presets.

```
 agent (Claude Code, Codex, ...) ──MCP──> solidslicer ──MCP──> solidcraft-cli  (model, screenshot, measure, export 3MF)
                                              │
                                              ├──CLI──> PrusaSlicer  (flatten presets, slice, stats, preview image)
                                              └──HTTP─> PrusaLink / OctoPrint / Moonraker  (upload, optionally start)
```

## Install

Prerequisites: SolidCraft (provides `solidcraft-cli`) and PrusaSlicer 2.9+ installed. Then:

```sh
claude mcp add --scope user solidslicer -- uvx --from git+https://github.com/jordanhubbard/SolidSlicer solidslicer mcp
uvx --from git+https://github.com/jordanhubbard/SolidSlicer solidslicer doctor   # shows what was found
```

`--scope user` makes it available in every directory; the default (`local`) would tie it to whichever project you ran the command in.

Codex: `codex mcp add solidslicer -- uvx --from git+https://github.com/jordanhubbard/SolidSlicer solidslicer mcp`, or in `~/.codex/config.toml`:

```toml
[mcp_servers.solidslicer]
command = "uvx"
args = ["--from", "git+https://github.com/jordanhubbard/SolidSlicer", "solidslicer", "mcp"]
startup_timeout_sec = 60   # the first uvx run fetches and builds the package
tool_timeout_sec = 600     # slicing a large part can take minutes
default_tools_approval_mode = "approve"   # needed for `codex exec`: otherwise every modelling call is rejected
```

Register SolidSlicer *instead of* SolidCraft's own MCP server, not beside it: it already re-exposes SolidCraft's tools, and with both an agent can model in one session and slice another (empty) one.

Any MCP client works the same way (command `uvx`, args `["--from", "git+https://github.com/jordanhubbard/SolidSlicer", "solidslicer", "mcp"]`).

If the SolidCraft desktop app is open with **Preferences → Assistant → Agents through MCP** enabled, the agent models inside that window and you watch it work. Otherwise a headless session is used. Force headless with `SOLIDSLICER_SOLIDCRAFT_MODE=headless`.

## What the agent gets

| Tool | Purpose |
|---|---|
| SolidCraft tools (`find_commands`, `call_command`, `batch`, `measure`, `inspect_design`, `screenshot`, ...) | Model and look at the part |
| `slice` | Export the design and slice it. Returns time, filament, bed fit, warnings and PrusaSlicer's preview image. Never prints |
| `make_and_print` | Save + export + slice + upload in one step. Queues only unless `start_print=true` |
| `upload_to_printer` | Upload existing G-code to a printer |
| `open_in_prusaslicer` | Open a model/project in PrusaSlicer, or G-code in its viewer (replacing the previous SolidSlicer viewer) |
| `list_presets`, `export_for_print`, `solidslicer_status` | Presets, raw export, diagnostics |

Presets default to whatever is selected in your PrusaSlicer GUI. SolidSlicer resolves PrusaSlicer's vendor-bundle inheritance itself, because the CLI cannot select a preset by name. Pass `bodies` to print only some bodies (construction leftovers otherwise print as extra objects), and `printer_preset`, `print_preset`, `filament_preset` or `overrides` (e.g. `{"layer_height": 0.15, "support_material": true}`) to change them. The model is centred on the bed, and the result is rejected if it does not fit.

Before slicing, SolidSlicer checks the design itself: overlapping bodies are refused (they print as colliding objects, and PrusaSlicer 2.9's CLI crashes on them; 3.0 reports a warning instead). After slicing it reports whether support material was actually generated, and warns when supports are "on" but `support_material_auto` is off (PrusaSlicer then supports only painted enforcers, i.e. nothing).

**Safety:** printing is physical. Nothing starts a print unless the agent passes `start_print=true`, and its instructions say to do that only after you have seen the preview and said go.

## Printers

Direct upload (no PrusaSlicer needed at upload time) works for PrusaLink, OctoPrint and Moonraker. Configure in `~/.config/solidslicer/config.toml`:

```toml
workdir = "~/SolidSlicer"
default_printer = "core"

[defaults]            # optional; otherwise PrusaSlicer's selected presets are used
filament = "Prusament PLA @COREONE HF0.4"

[printers.core]
type = "prusalink"    # or octoprint, moonraker
url = "http://192.168.1.50"
api_key_file = "~/.config/solidslicer/prusalink.key"   # or api_key_env / api_key; username + password(_file) for digest auth
storage = "usb"
```

PrusaSlicer *physical printers* of type PrusaLink or OctoPrint are picked up automatically.

**Prusa Connect (cloud) printers cannot be uploaded to from outside PrusaSlicer**: the login is an OAuth session held by the app. For those, `make_and_print` slices, then reports a hand-off and the agent uses `open_in_prusaslicer` so you press *Send to Connect*. A `--upload` action in the PrusaSlicer CLI would remove this limitation; it is the one upstream hook this project would like.

## Development

```sh
uv sync && uv run pytest                 # unit tests
uv run pytest -m integration             # end to end; needs PrusaSlicer + SolidCraft (runs SolidCraft headless)
```

PrusaSlicer is AGPL-3.0 and is only run as a separate process; SolidCraft is MIT/Apache-2.0. SolidSlicer is MIT.
Generated parts should be inspected before printing; see the disclaimers of both projects.
