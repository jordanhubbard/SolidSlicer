import http.server
import threading
from pathlib import Path

import pytest

from solidslicer import hosts
from solidslicer.config import PrinterHost
from solidslicer.presets import PresetLibrary
from solidslicer.slicer import parse_gcode


def _lib(tmp_path):
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "V.ini").write_text(
        "[print:*common*]\nlayer_height = 0.3\nperimeters = 2\n\n[print:Fast]\ninherits = *common*\nlayer_height = 0.2\n\n"
        "[printer:P]\nbed_shape = 0x0,100x0,100x100,0x100\ndefault_print_profile = Fast\n\n[filament:F]\ntemperature = 215\n")
    (tmp_path / "PrusaSlicer.ini").write_text("[presets]\nprint = Fast\nprinter = P\nfilament = F\n")
    return PresetLibrary(tmp_path)


def test_inheritance_and_overrides(tmp_path):
    lib = _lib(tmp_path)
    cfg = dict(l.split(" = ", 1) for l in lib.flatten("P", "Fast", "F", {"fill-density": "20%", "support_material": True}).splitlines())
    assert cfg["layer_height"] == "0.2" and cfg["perimeters"] == "2"  # child overrides parent, parent supplies the rest
    assert cfg["fill_density"] == "20%" and cfg["support_material"] == "1"
    assert "inherits" not in cfg and "default_print_profile" not in cfg
    assert lib.selected()["printer"] == "P" and lib.names("print") == ["Fast"]


def test_unknown_preset(tmp_path):
    with pytest.raises(ValueError, match="no print preset"):
        _lib(tmp_path).resolve("print", "Nope")


def test_gcode_stats_ignore_start_gcode(tmp_path):
    g = tmp_path / "a.gcode"
    g.write_text("G1 X230 Y-2 E5\n;LAYER_CHANGE\nG1 X50 Y60 E1\nG1 X70 Y80 E1\nG1 X999 Y999 E-1\n"
                 "; estimated printing time (normal mode) = 5m 2s\n; filament used [g] = 1.5\n")
    st = parse_gcode(g, [(0, 0), (100, 0), (100, 100), (0, 100)])
    assert st["extent_mm"]["x"] == [50, 70] and st["fits_bed"] and st["print_time"] == "5m 2s" and st["layers"] == 1


class _Handler(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_PUT(self):
        n = int(self.headers.get("Content-Length", 0))
        _Handler.seen.append((self.command, self.path, dict(self.headers), self.rfile.read(n)))
        self.send_response(201)
        self.end_headers()

    def log_message(self, *a):
        pass


def test_prusalink_upload_and_refusals(tmp_path):
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    g = tmp_path / "part.gcode"
    g.write_text("G28\n")
    host = PrinterHost("p", "prusalink", f"http://127.0.0.1:{srv.server_port}", api_key="k")
    assert hosts.upload(host, g, start=False)["started"] is False
    cmd, path, headers, body = _Handler.seen[-1]
    assert path == "/api/v1/files/usb/part.gcode" and headers["X-Api-Key"] == "k" and headers["Print-After-Upload"] == "?0"
    hosts.upload(host, g, start=True)
    assert _Handler.seen[-1][2]["Print-After-Upload"] == "?1"
    secret = tmp_path / "id_rsa"
    secret.write_text("x")
    with pytest.raises(hosts.HostError, match="not a G-code"):
        hosts.upload(host, secret)
    srv.shutdown()


def test_only_our_gcode_viewers_are_stale(tmp_path):
    from solidslicer.viewer import stale_viewers
    work = tmp_path / "SolidSlicer"
    ps = (f"  101 /Apps/PrusaSlicer --gcodeviewer {work}/turtle/turtle.gcode\n"
          f"  102 /Apps/PrusaSlicer --gcodeviewer /Users/me/Downloads/other.gcode\n"
          f"  103 /Apps/PrusaSlicer\n"
          f"  104 /Apps/PrusaSlicer --gcodeviewer {work}-old/x.gcode\n")
    assert stale_viewers(ps, work) == [101]


def test_support_accounting_and_auto_off_warning(tmp_path):
    from solidslicer.slicer import support_warnings
    g = tmp_path / "s.gcode"
    g.write_text("M83\n;LAYER_CHANGE\n;TYPE:External perimeter\nG1 X1 Y1 E2.0\n;TYPE:Support material\nG1 X2 Y2 E0.5\n"
                 "G1 X3 Y3 E0.25\n;TYPE:Support material interface\nG1 X4 Y4 E0.25\n;TYPE:Perimeter\nG1 X5 Y5 E1\n")
    st = parse_gcode(g)
    assert st["support"] == {"present": True, "filament_mm": 1.0}
    none = {"support": {"present": False, "filament_mm": 0.0}}
    assert "generated NO support" in support_warnings("support_material = 1\nsupport_material_auto = 0\n", none)[0]
    assert support_warnings("support_material = 1\nsupport_material_auto = 1\n", none) == []
    assert support_warnings("support_material = 1\nsupport_material_auto = 0\n", st) == []


def test_absolute_extrusion_support(tmp_path):
    g = tmp_path / "a.gcode"
    g.write_text("M82\nG92 E0\n;LAYER_CHANGE\n;TYPE:Perimeter\nG1 X1 Y1 E2\n;TYPE:Support material\nG1 X2 Y2 E3.5\n;TYPE:Perimeter\nG1 X3 Y3 E4\n")
    assert parse_gcode(g)["support"]["filament_mm"] == 1.5


def test_crash_message_explains_overlap():
    from solidslicer.slicer import failure_message
    msg = failure_message(-11, "", "[2026] [0x1] [error]   gcode path conflicts found between Rim and Belly\n")
    assert "crashed (signal 11)" in msg and "Rim and Belly" in msg and "join the overlapping bodies" in msg
    assert failure_message(1, "", "boom").startswith("PrusaSlicer failed")


def test_secret_from_file(tmp_path):
    key = tmp_path / "k"
    key.write_text("abc123\n")
    h = PrinterHost.from_table("p", {"type": "prusalink", "url": "http://x/", "api_key_file": str(key)})
    assert h.api_key == "abc123" and h.url == "http://x"
