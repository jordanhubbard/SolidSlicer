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
