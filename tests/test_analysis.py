"""Parser tests against trimmed real OrcaSlicer 2.5 output (tests/fixtures/)
plus small synthetic cases for edge cases the samples don't cover."""

import os
import pathlib

import pytest

from octoprint_quickdeets import analysis, plates

FIXTURES = pathlib.Path(__file__).parent / "fixtures"

# Expected values were taken from the *untrimmed* original files, so these
# tests also prove the fixture trimming preserved everything that matters.
EXPECTED = {
    "cat_body_2swaps_smooth.gcode": dict(
        layers=315, swaps=2, swap_layers=[117, 132], swap_tools=[0, 2],
        swap_colours=["#ff0000", "#FFFFFF"], plate="smooth", plate_raw="High Temp Plate",
        est=3546, first_r=59, objects=[("cat body", 1)],
    ),
    "ferrero_bases_4swaps_smooth.gcode": dict(
        layers=108, swaps=4, swap_layers=[40, 47, 66, 73], swap_tools=[1, 0, 1, 0],
        swap_colours=["#ae8301", "#6c4938", "#ae8301", "#6c4938"], plate="smooth",
        plate_raw="High Temp Plate", est=8883, first_r=None, objects=[("ferrero wrapper", 4)],
    ),
    "elf_hat_2swaps_textured.gcode": dict(
        layers=155, swaps=2, swap_layers=[20, 119], swap_tools=[1, 2],
        swap_colours=["#4E742D", "#FFFFFF"], plate="textured", plate_raw="Textured PEI Plate",
        est=1520, first_r=None, objects=[("elf hat", 1)],
    ),
    "snowman_nose_single_textured.gcode": dict(
        layers=29, swaps=0, swap_layers=[], swap_tools=[], swap_colours=[],
        plate="textured", plate_raw="Textured PEI Plate", est=384, first_r=None,
        objects=[("snowman nose", 1)],
    ),
    "toy_sack_collar_1swap_smooth.gcode": dict(
        layers=85, swaps=1, swap_layers=[23], swap_tools=[1], swap_colours=["#BF312E"],
        plate="smooth", plate_raw="High Temp Plate", est=3137, first_r=52,
        objects=[("sack collar", 2)],
    ),
    "elf_arms_puck_3objects_textured.gcode": dict(
        layers=140, swaps=0, swap_layers=[], swap_tools=[], swap_colours=[],
        plate="textured", plate_raw="Textured PEI Plate", est=2332, first_r=38,
        objects=[("elf arm (left)", 1), ("elf arm (right)", 1), ("elf stem puck", 1)],
    ),
}


@pytest.fixture(scope="module", params=sorted(EXPECTED))
def analyzed(request):
    return request.param, analysis.analyze_file(str(FIXTURES / request.param)), EXPECTED[request.param]


def test_layers(analyzed):
    name, r, exp = analyzed
    assert r["layers"]["total"] == exp["layers"]
    assert r["layers"]["header_total"] == exp["layers"]
    assert len(r["layers"]["offsets"]) == exp["layers"]
    assert None not in r["layers"]["z"]
    assert r["layers"]["z"] == sorted(r["layers"]["z"])
    assert r["layers"]["offsets"] == sorted(r["layers"]["offsets"])


def test_swaps(analyzed):
    name, r, exp = analyzed
    sw = r["swaps"]
    assert sw["total"] == exp["swaps"]
    # Orca's footer only has "total filament change" for multi-colour prints
    assert (sw["slicer_total"] or 0) == exp["swaps"]
    assert [e["layer"] for e in sw["events"]] == exp["swap_layers"]
    assert [e["tool"] for e in sw["events"]] == exp["swap_tools"]
    assert [e["colour"] for e in sw["events"]] == exp["swap_colours"]
    assert all(e["kind"] == "M600" for e in sw["events"])
    assert all(e["message"].startswith("Change to Extruder") for e in sw["events"])


def test_plate(analyzed):
    name, r, exp = analyzed
    assert r["plate"]["kind"] == exp["plate"]
    assert r["plate"]["raw"] == exp["plate_raw"]
    assert r["plate"]["source"] == "config"  # samples predate the PLATE_TYPE start-gcode line


def test_time(analyzed):
    name, r, exp = analyzed
    t = r["time"]
    assert r["slicer"]["estimated_time_s"] == exp["est"]
    assert r["slicer"]["name"] == "OrcaSlicer"
    assert t["m73_offsets"] == sorted(t["m73_offsets"])
    assert t["m73_remaining_min"][-1] == 0
    assert t["m73_percent"][-1] == 100
    # M73 R starts at roughly the slicer's total estimate (minutes, rounded)
    assert abs(t["m73_remaining_min"][0] * 60 - exp["est"]) <= 90
    if exp["first_r"] is not None:
        assert t["m73_remaining_min"][0] == exp["first_r"]


def test_objects(analyzed):
    name, r, exp = analyzed
    o = r["objects"]
    assert [(g["name"], g["count"]) for g in o["names"]] == exp["objects"]
    assert o["total"] == sum(c for _, c in exp["objects"])


FILAMENT_TIMELINES = {
    "cat_body_2swaps_smooth.gcode": ["Insignia - White", "Comgrow - Red", "Insignia - White"],
    "ferrero_bases_4swaps_smooth.gcode": ["3DHoJor - Brown", "GeeeTech - Gold", "3DHoJor - Brown",
                                          "GeeeTech - Gold", "3DHoJor - Brown"],
    "elf_hat_2swaps_textured.gcode": ["Insignia - White", "Insignia - Jungle Green", "Insignia - White"],
    "snowman_nose_single_textured.gcode": ["Deeplee - Orange"],
    "toy_sack_collar_1swap_smooth.gcode": ["GeeeTech - Gold", "Insignia - Brick Red"],
    "elf_arms_puck_3objects_textured.gcode": ["Insignia - Jungle Green"],
}


def test_filament_timeline(analyzed):
    name, r, exp = analyzed
    f = r["filaments"]
    names = [f["slots"][t]["name"] for t in f["timeline"]["tools"]]
    assert names == FILAMENT_TIMELINES[name]
    assert f["timeline"]["offsets"] == sorted(f["timeline"]["offsets"])
    # the starting filament is set before the first layer
    assert f["timeline"]["offsets"][0] < r["layers"]["offsets"][0]
    # every swap switches to the filament the next timeline entry names
    assert [e["filament"] for e in r["swaps"]["events"]] == names[1:]


def test_filament_slots_parsing():
    slots = analysis.filament_slots({
        "filament_settings_id": '"3DHoJor - Brown";"GeeeTech - Gold(Ferrero Rocher Clicker.3mf)";'
                                '"Odd; name (Spool #31)";',
        "filament_type": "PLA;PLA;PETG",
        "filament_colour": "#6c4938;#ae8301;#FFFFFF",
    })
    assert [x["name"] for x in slots] == ["3DHoJor - Brown", "GeeeTech - Gold", "Odd; name (Spool #31)", None]
    assert slots[2] == {"name": "Odd; name (Spool #31)", "type": "PETG", "colour": "#FFFFFF"}
    assert analysis.filament_slots({}) == []


def test_filament_header_fallback_and_t_commands():
    # no MANUAL_TOOL_CHANGE markers: first slot of the "; filament:" header
    r = run("; filament: 2,3\n;LAYER_CHANGE\nG1 X1 E1\n")
    assert r["filaments"]["timeline"] == {"offsets": [0], "tools": [1]}
    # real T commands, consecutive duplicates collapsed
    r = run("T1\n;LAYER_CHANGE\nG1 X1 E1\nT1\nT0\n")
    assert r["filaments"]["timeline"]["tools"] == [1, 0]


def test_swaps_sit_between_layer_markers(analyzed):
    name, r, exp = analyzed
    offs = r["layers"]["offsets"]
    for ev in r["swaps"]["events"]:
        assert offs[ev["layer"] - 1] < ev["offset"]
        if ev["layer"] < len(offs):
            assert ev["offset"] < offs[ev["layer"]]


def test_offsets_are_byte_offsets_of_line_starts():
    path = FIXTURES / "cat_body_2swaps_smooth.gcode"
    r = analysis.analyze_file(str(path))
    data = path.read_bytes()
    for off in r["layers"]["offsets"][:5] + r["layers"]["offsets"][-5:]:
        assert data[off:off + len(b";LAYER_CHANGE")] == b";LAYER_CHANGE"
    for ev in r["swaps"]["events"]:
        assert data[ev["offset"]:ev["offset"] + 4] == b"M600"
    assert r["size"] == len(data)


def test_cache_validity(tmp_path):
    p = FIXTURES / "snowman_nose_single_textured.gcode"
    r = analysis.analyze_file(str(p))
    st = os.stat(p)
    assert analysis.is_current(r, st.st_size, st.st_mtime)
    assert not analysis.is_current(r, st.st_size + 1, st.st_mtime)
    assert not analysis.is_current(dict(r, analyzer_version=-1), st.st_size, st.st_mtime)
    assert not analysis.is_current(None, st.st_size, st.st_mtime)


# ---- synthetic edge cases ---------------------------------------------------


def run(text):
    return analysis.analyze_lines(text.encode().splitlines(keepends=True))


def test_plate_type_marker_wins_over_config():
    r = run("; PLATE_TYPE = Cool Plate\nG1 X1 E1\n; curr_bed_type = Textured PEI Plate\n")
    assert r["plate"] == {"kind": "cryogrip", "label": "CryoGrip", "raw": "Cool Plate",
                          "recognized": True, "source": "marker"}


def test_plate_name_marker():
    r = run(";TYPE:Custom\n; PLATE_TYPE = High Temp Plate\n"
            "; PLATE_NAME = sack collar - white rope, wood from 3.56 (layer 23)\nG90\n"
            "; PLATE_NAME = later lines are ignored\n")
    assert r["plate_name"] == {"name": "sack collar - white rope, wood from 3.56 (layer 23)", "marker": True}
    assert r["plate"]["kind"] == "smooth" and r["plate"]["source"] == "marker"


@pytest.mark.parametrize("text,expected", [
    ("; PLATE_NAME = \n", {"name": None, "marker": True}),              # unnamed plate
    ("; PLATE_NAME = {plate_name}\n", {"name": None, "marker": True}),  # not expanded
    ("G1 X1\n", {"name": None, "marker": False}),                       # line not added
])
def test_plate_name_absent(text, expected):
    assert run(text)["plate_name"] == expected


def test_existing_fixtures_have_no_plate_name(analyzed):
    assert analyzed[1]["plate_name"] == {"name": None, "marker": False}


def test_supertack_marker_is_cryogrip():
    r = run("; PLATE_TYPE = Supertack Plate\n")
    assert r["plate"] == {"kind": "cryogrip", "label": "CryoGrip", "raw": "Supertack Plate",
                          "recognized": True, "source": "marker"}


def test_unrendered_placeholder_is_unrecognized():
    # If the placeholder isn't expanded (e.g. pasted into the wrong field)
    r = run("; PLATE_TYPE = {curr_bed_type}\n")
    assert r["plate"]["kind"] == "unknown" and r["plate"]["raw"] == "{curr_bed_type}"


def test_no_plate_info():
    assert run("G1 X1\n")["plate"]["kind"] == "none"


@pytest.mark.parametrize("raw,kind", [
    ("Textured PEI Plate", "textured"),
    ("High Temp Plate", "smooth"),
    ("Smooth PEI Plate", "smooth"),
    ("Cool Plate", "cryogrip"),
    ("cool plate", "cryogrip"),
    ("Supertack Plate", "cryogrip"),
    ("SuperTack Plate", "cryogrip"),
    ("Cool Plate (SuperTack)", "cryogrip"),
    ("Engineering Plate", "unknown"),
    ("Textured Cool Plate", "unknown"),
    ("", "none"),
    (None, "none"),
])
def test_plate_mapping(raw, kind):
    assert plates.classify(raw)["kind"] == kind


def test_t_commands_count_as_swaps_only_when_tool_changes():
    r = run(
        "T0\n"                 # initial tool select, not a swap
        ";LAYER_CHANGE\n;Z:0.2\nG1 X1 E1\n"
        "T0\n"                 # same tool, not a swap
        ";LAYER_CHANGE\n;Z:0.4\nG1 X2 E1\n"
        "T1\n"                 # swap
        "G1 X3 E1\n"
        ";LAYER_CHANGE\n;Z:0.6\n"
        "M600\nT0\n"           # M600 + T in one block = one swap
        "G1 X4 E1\n"
    )
    ev = r["swaps"]["events"]
    assert [(e["kind"], e["layer"], e["tool"]) for e in ev] == [("T", 2, 1), ("M600", 3, 0)]


def test_object_grouping_and_order():
    r = run(
        "; printing object gnome nose id:2 copy 0\n"
        "; printing object elf shoe (left) id:0 copy 0\n"
        "; printing object elf shoe (left) id:1 copy 0\n"
        "; stop printing object elf shoe (left) id:1 copy 0\n"
        "; printing object elf shoe (left) id:0 copy 0\n"   # same instance again, next layer
        "; printing object elf shoe (left) id:0 copy 1\n"   # a copy counts as another object
        "; printing object   spaced  name  id:3 copy 0\n"
    )
    assert r["objects"] == {
        "total": 5,
        "names": [
            {"name": "elf shoe (left)", "count": 3},
            {"name": "gnome nose", "count": 1},
            {"name": "spaced  name", "count": 1},
        ],
    }


def test_no_object_labels():
    assert run("G1 X1 E1\n")["objects"] == {"total": 0, "names": []}


def test_m600_lookalikes_ignored():
    r = run("M6000\n; M600 in a comment\nM600 ; real one\n")
    assert r["swaps"]["total"] == 1


def test_m73_variants():
    r = run("M73 P0 R10\nM73 R5\nM73 P50\nM73 Q10 S20\nM73 P100 R0\n")
    # lines without R carry no time info and are skipped
    assert r["time"]["m73_remaining_min"] == [10, 5, 0]
    assert r["time"]["m73_percent"] == [0, None, 100]


def test_crlf_offsets():
    text = b";LAYER_CHANGE\r\n;Z:0.2\r\nM600\r\n;LAYER_CHANGE\r\n"
    r = analysis.analyze_lines(text.splitlines(keepends=True))
    assert r["layers"]["offsets"] == [0, text.index(b";LAYER_CHANGE", 1)]
    assert r["swaps"]["events"][0]["offset"] == text.index(b"M600")


@pytest.mark.parametrize("s,secs", [("59m 6s", 3546), ("2h 28m 3s", 8883), ("1d 0h 0m 1s", 86401), ("", None)])
def test_parse_duration(s, secs):
    assert analysis.parse_duration(s) == secs


# ---- optional: full samples --------------------------------------------------

SAMPLES = os.environ.get("QUICKDEETS_SAMPLES")


@pytest.mark.skipif(not SAMPLES or not pathlib.Path(SAMPLES).is_dir(), reason="QUICKDEETS_SAMPLES not set")
def test_all_full_samples_self_consistent():
    files = [p for p in pathlib.Path(SAMPLES).rglob("*.gcode") if "old versions" not in str(p)]
    if not files:
        pytest.skip("no .gcode under QUICKDEETS_SAMPLES")
    for p in files:
        r = analysis.analyze_file(str(p))
        assert r["layers"]["total"] == len(r["layers"]["offsets"]), p
        assert r["swaps"]["total"] == (r["swaps"]["slicer_total"] or 0), p
        assert r["time"]["m73_offsets"], p
        assert r["plate"]["kind"] != "none", p
        tools = r["filaments"]["timeline"]["tools"]
        assert tools and r["filaments"]["slots"][tools[0]]["name"], p
        assert len(tools) == r["swaps"]["total"] + 1, p
