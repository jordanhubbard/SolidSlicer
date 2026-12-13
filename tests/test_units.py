# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Jordan Hubbard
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


def _three_mf(tmp_path, tris_xml, objects_extra=""):
    import zipfile
    model = f'''<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
 <resources>
  <basematerials id="1"><base name="A" displaycolor="#FF0000"/><base name="A face 1" displaycolor="#00FF00FF"/></basematerials>
  <object id="2" type="model" name="A" pid="1" pindex="0"><mesh><vertices>
   <vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="0"/><vertex x="0" y="0" z="10"/>
  </vertices><triangles>{tris_xml}</triangles></mesh></object>{objects_extra}
 </resources>
 <build><item objectid="2"/></build>
</model>'''
    p = tmp_path / "in.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"></Types>')
        z.writestr("3D/3dmodel.model", model)
    return p


def test_paint_codes_match_prusaslicer_encoding():
    from solidslicer.multicolor import paint_code
    assert [paint_code(i) for i in (1, 2, 3, 4, 5, 16)] == ["4", "8", "0C", "1C", "2C", "DC"]


def test_multicolor_paints_every_triangle_by_area(tmp_path):
    import zipfile
    from solidslicer.multicolor import make_multicolor
    # three faces keep the object colour (red), one big face is green
    src = _three_mf(tmp_path, '<triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="1" v3="3"/>'
                              '<triangle v1="0" v2="3" v3="2"/><triangle v1="1" v2="2" v3="3" pid="1" p1="1"/>')
    r = make_multicolor(src, tmp_path / "out.3mf")
    assert [f["color"] for f in r.filaments] == ["#FF0000", "#00FF00"] and r.triangles == 4
    xml = zipfile.ZipFile(tmp_path / "out.3mf").read("3D/3dmodel.model").decode()
    assert xml.count('paint_color="4"') == 3 and xml.count('paint_color="8"') == 1
    assert xml.count('slic3rpe:mmu_segmentation=') == 4
    ct = zipfile.ZipFile(tmp_path / "out.3mf").read("[Content_Types].xml").decode()
    assert 'Extension="json"' in ct
    # a fixed order wins over area
    r2 = make_multicolor(src, tmp_path / "o2.3mf", order=["#00ff00"])
    assert r2.filaments[0]["color"] == "#00FF00"
