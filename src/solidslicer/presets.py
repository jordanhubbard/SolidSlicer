"""Resolve PrusaSlicer preset names into one flat config that `prusa-slicer --load` accepts.

PrusaSlicer keeps its stock presets in vendor bundles (`vendor/*.ini`, sections such as
`[printer:NAME]` that `inherits` other sections) and a user's own presets as flat `.ini` files in
`printer/`, `print/` and `filament/`. The CLI cannot select a preset by name, so we flatten the
inheritance chain ourselves.
"""

from __future__ import annotations

import re
from pathlib import Path

KINDS = ("printer", "print", "filament")
# Bundle bookkeeping that is not a slicing option.
_DROP = {"inherits", "renamed_from", "alias", "default_print_profile", "default_filament_profile"}


def _parse(text: str) -> tuple[dict[tuple[str, str], dict[str, str]], dict[str, str]]:
    """(sections keyed by (kind, name), keys outside any section)."""
    sections: dict[tuple[str, str], dict[str, str]] = {}
    top: dict[str, str] = {}
    cur = top
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#;":
            continue
        m = re.match(r"\[([a-z_]+):(.+)\]$", line)
        if m:
            cur = sections.setdefault((m.group(1), m.group(2)), {})
            continue
        if line.startswith("["):
            cur = {}
            continue
        k, sep, v = line.partition("=")
        if sep:
            cur[k.strip()] = v.strip()
    return sections, top


class PresetLibrary:
    def __init__(self, datadir: Path):
        self.datadir = datadir
        self._vendor: dict[tuple[str, str], dict[str, str]] = {}
        for f in sorted((datadir / "vendor").glob("*.ini")):
            self._vendor.update(_parse(f.read_text(errors="replace"))[0])

    # -- discovery ---------------------------------------------------------------------------
    def user_names(self, kind: str) -> list[str]:
        return sorted(p.stem for p in (self.datadir / kind).glob("*.ini"))

    def names(self, kind: str, query: str = "") -> list[str]:
        names = {n for (k, n) in self._vendor if k == kind and not n.startswith("*")}
        names.update(self.user_names(kind))
        q = query.lower()
        return sorted(n for n in names if q in n.lower())

    def selected(self) -> dict[str, str]:
        """The presets selected in the PrusaSlicer GUI (its `[presets]` section)."""
        ini = self.datadir / "PrusaSlicer.ini"
        if not ini.exists():
            return {}
        out: dict[str, str] = {}
        in_presets = False
        for line in ini.read_text(errors="replace").splitlines():
            line = line.strip()
            if line.startswith("["):
                in_presets = line == "[presets]"
            elif in_presets and "=" in line:
                k, _, v = line.partition("=")
                if k.strip() in KINDS and v.strip():
                    out[k.strip()] = v.strip()
        return out

    # -- resolution --------------------------------------------------------------------------
    def resolve(self, kind: str, name: str, _seen: tuple = ()) -> dict[str, str]:
        if (kind, name) in _seen:
            raise ValueError(f"{kind} preset {name!r} inherits from itself")
        seen = _seen + ((kind, name),)
        user = self.datadir / kind / f"{name}.ini"
        if user.exists():
            sections, own = _parse(user.read_text(errors="replace"))
            own = own or sections.get((kind, name), {})
        elif (kind, name) in self._vendor:
            own = self._vendor[(kind, name)]
        else:
            raise ValueError(f"no {kind} preset named {name!r}; see list_presets")
        merged: dict[str, str] = {}
        for parent in filter(None, (p.strip().strip('"') for p in own.get("inherits", "").split(";"))):
            merged.update(self.resolve(kind, parent, seen))
        merged.update({k: v for k, v in own.items() if k not in _DROP})
        return merged

    def flatten(self, printer: str, print_: str, filament: str, overrides: dict | None = None) -> str:
        cfg: dict[str, str] = {}
        for kind, name in (("print", print_), ("filament", filament), ("printer", printer)):
            cfg.update(self.resolve(kind, name))
            cfg[f"{kind}_settings_id"] = name
        for k, v in (overrides or {}).items():
            cfg[k.replace("-", "_")] = _fmt(v)
        return "".join(f"{k} = {v}\n" for k, v in cfg.items())


def _fmt(v) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (list, tuple)):
        return ",".join(_fmt(x) for x in v)
    return str(v)
