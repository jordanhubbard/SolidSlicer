from solidslicer.config import load_settings
from solidslicer.lint import lint


def _body(name, lo, hi, closed=True, vol=1000.0):
    return {"name": name, "closed": closed, "volume_mm3": vol, "bbox": {"min": lo, "max": hi}}


def test_single_closed_body_is_ok():
    r = lint({"bodies": [_body("A", [0, 0, 0], [30, 20, 10])]}, None, (250, 220, 270))
    assert r["ok"] and r["size_mm"] == [30, 20, 10] and r["warnings"] == []


def test_overlap_and_open_bodies_are_errors():
    m = {"bodies": [_body("A", [0, 0, 0], [10, 10, 10]), _body("B", [5, 0, 0], [15, 10, 10], closed=False)]}
    r = lint(m, {"interferences": [{"a": "A", "b": "B", "volume_mm3": 500}]})
    assert not r["ok"] and len(r["errors"]) == 2
    assert any("not closed" in e for e in r["errors"]) and any("overlap" in e for e in r["errors"])


def test_build_volume_and_floating_and_multiple_bodies():
    big = lint({"bodies": [_body("A", [0, 0, 0], [300, 10, 10])]}, None, (250, 220, 270))
    assert not big["ok"] and "build volume" in big["errors"][0]
    rotated = lint({"bodies": [_body("A", [0, 0, 0], [200, 240, 10])]}, None, (250, 220, 270))
    assert rotated["ok"]  # fits when turned on the bed
    two = lint({"bodies": [_body("A", [0, 0, 2], [5, 5, 5]), _body("B", [9, 0, 2], [12, 5, 5])]}, {"interferences": []})
    assert two["ok"] and any("separate objects" in w for w in two["warnings"]) and any("Z=2.00" in w for w in two["warnings"])


def test_empty_design():
    assert not lint({"bodies": []}, None)["ok"]


def test_settings(tmp_path, monkeypatch):
    cfg = tmp_path / "c.toml"
    cfg.write_text('slicer = "prusa"\nformat = "STL"\nbuild_volume = [250, 220, 270]\nworkdir = "%s"\n' % tmp_path)
    monkeypatch.setenv("SOLIDSLICER_CONFIG", str(cfg))
    monkeypatch.delenv("SOLIDSLICER_SLICER", raising=False)
    s = load_settings()
    assert s.slicer == "prusa" and s.format == "stl" and s.build_volume == (250.0, 220.0, 270.0)
