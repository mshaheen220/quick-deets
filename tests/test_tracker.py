"""Live snapshot tests: simulate a print by walking OctoPrint's filepos through a fixture."""

import pathlib

import pytest

from octoprint_quickdeets import analysis, tracker

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def cat():
    return analysis.analyze_file(str(FIXTURES / "cat_body_2swaps_smooth.gcode"))


def line_end(a, offset):
    """OctoPrint's filepos after reading the line that starts at ``offset``."""
    data = (FIXTURES / "cat_body_2swaps_smooth.gcode").read_bytes()
    return data.index(b"\n", offset) + 1


def test_idle_shows_full_print(cat):
    s = tracker.LiveJob("cat.gcode", analysis=cat).snapshot("idle")
    assert s["layer"] == {"current": 0, "total": 315, "z": None}
    assert s["time"]["source"] == "slicer"
    assert s["time"]["remaining_s"] == 59 * 60  # first M73 R59
    assert s["swaps"]["total"] == 2 and s["swaps"]["remaining"] == 2
    assert s["swaps"]["next"]["layer"] == 117
    assert s["plate"]["kind"] == "smooth"
    assert s["objects"] == {"total": 1, "names": [{"name": "cat body", "count": 1}]}
    assert s["plate_name"] is None


def test_layer_tracks_filepos(cat):
    job = tracker.LiveJob("cat.gcode", analysis=cat)
    offs = cat["layers"]["offsets"]
    # just before layer 10's marker is read -> still layer 9
    assert job.snapshot("printing", filepos=offs[9])["layer"]["current"] == 9
    # once the marker line has been read -> layer 10
    s = job.snapshot("printing", filepos=line_end(cat, offs[9]))
    assert s["layer"]["current"] == 10
    assert s["layer"]["z"] == pytest.approx(cat["layers"]["z"][9])


def test_time_is_monotonic(cat):
    job = tracker.LiveJob("cat.gcode", analysis=cat)
    prev = None
    for pos in range(0, cat["size"], cat["size"] // 200):
        t = job.snapshot("printing", filepos=pos)["time"]["remaining_s"]
        if prev is not None:
            assert t <= prev
        prev = t
    assert job.snapshot("printing", filepos=cat["size"])["time"]["remaining_s"] == 0


def test_swap_countdown_and_progression(cat):
    job = tracker.LiveJob("cat.gcode", analysis=cat)
    ev1, ev2 = cat["swaps"]["events"]

    s = job.snapshot("printing", filepos=0)
    first_eta = s["swaps"]["next"]["in_s"]
    assert s["swaps"]["next"]["source"] == "slicer"
    assert 0 < first_eta < s["time"]["remaining_s"]

    s = job.snapshot("printing", filepos=ev1["offset"] - 1)
    assert s["swaps"]["remaining"] == 2
    assert s["swaps"]["next"]["in_s"] <= 60

    # M600 has been read & sent: printer is waiting for filament
    job.on_swap_sent()
    s = job.snapshot("printing", filepos=line_end(cat, ev1["offset"]))
    assert s["swaps"]["awaiting"] is True
    assert s["swaps"]["current"] == {"layer": 117, "message": "Change to Extruder 1",
                                     "colour": "#ff0000", "filament": "Comgrow - Red", "kind": "M600"}
    assert s["swaps"]["remaining"] == 1
    assert s["swaps"]["next"]["layer"] == 132
    assert s["swaps"]["next"]["colour"] == "#FFFFFF"

    job.on_motion_sent()  # resumed
    assert job.snapshot("printing", filepos=line_end(cat, ev1["offset"]))["swaps"]["awaiting"] is False

    s = job.snapshot("printing", filepos=line_end(cat, ev2["offset"]))
    assert s["swaps"]["remaining"] == 0 and s["swaps"]["next"] is None


def test_done(cat):
    s = tracker.LiveJob("cat.gcode", analysis=cat).snapshot("done")
    assert s["layer"]["current"] == 315
    assert s["time"]["remaining_s"] == 0
    assert s["swaps"]["remaining"] == 0


def test_no_analysis_falls_back_to_octoprint():
    job = tracker.LiveJob("sd.gcode", origin="printer", analysis=None)
    job.analysis_status = "unavailable"
    s = job.snapshot("printing", filepos=1000, octo_time_left=600, octo_time_left_origin="linear")
    assert s["time"] == {"remaining_s": 600, "source": "octoprint:linear", "total_s": None}
    assert s["swaps"]["total"] == 0
    assert s["plate"]["kind"] == "none"
    assert s["objects"] == {"total": 0, "names": []}


def test_no_m73_uses_approx_swap_eta():
    a = analysis.analyze_lines(
        b";LAYER_CHANGE\n;Z:0.2\nG1 X1 E1\n;LAYER_CHANGE\n;Z:0.4\nM600\nG1 X2 E1\n".splitlines(keepends=True)
    )
    s = tracker.LiveJob("x.gcode", analysis=a).snapshot("printing", filepos=10, octo_time_left=100)
    assert s["time"]["source"] == "octoprint"
    assert s["swaps"]["next"]["source"] == "approx"
    assert 0 < s["swaps"]["next"]["in_s"] < 100


def test_remaining_at_interpolates():
    a = {"size": 300, "time": {"m73_offsets": [0, 100, 200], "m73_remaining_min": [10, 8, 1]}}
    assert tracker.remaining_at(a, 0) == 600
    assert tracker.remaining_at(a, 50) == pytest.approx(540)
    assert tracker.remaining_at(a, 200) == 60
    assert tracker.remaining_at(a, 250) == pytest.approx(30)
    assert tracker.remaining_at(a, 300) == 0
    assert tracker.remaining_at({"time": {}}, 10) is None


def test_swap_list_through_a_print(cat):
    job = tracker.LiveJob("cat.gcode", analysis=cat)
    ev1, ev2 = cat["swaps"]["events"]

    def listing(**kw):
        return job.snapshot(**kw)["swaps"]["events"]

    idle = listing(state="idle")
    assert [(e["index"], e["layer"], e["colour"], e["status"]) for e in idle] == [
        (1, 117, "#ff0000", "upcoming"), (2, 132, "#FFFFFF", "upcoming")]
    assert 0 < idle[0]["in_s"] < idle[1]["in_s"]  # times from print start, increasing
    assert idle[0]["message"] == "Change to Extruder 1"

    job.on_swap_sent()
    at_swap = listing(state="paused", filepos=line_end(cat, ev1["offset"]))
    assert [e["status"] for e in at_swap] == ["now", "upcoming"]
    assert at_swap[0]["in_s"] == 0 and at_swap[1]["in_s"] > 0

    job.on_motion_sent()
    after = listing(state="printing", filepos=line_end(cat, ev1["offset"]) + 100)
    assert [e["status"] for e in after] == ["done", "upcoming"]
    assert after[0]["in_s"] is None

    done = listing(state="done")
    assert [e["status"] for e in done] == ["done", "done"]


def test_swap_list_empty_for_single_colour():
    a = analysis.analyze_file(str(FIXTURES / "snowman_nose_single_textured.gcode"))
    assert tracker.LiveJob("n.gcode", analysis=a).snapshot("idle")["swaps"]["events"] == []


def test_four_swap_list_order():
    a = analysis.analyze_file(str(FIXTURES / "ferrero_bases_4swaps_smooth.gcode"))
    ev = tracker.LiveJob("f.gcode", analysis=a).snapshot("idle")["swaps"]["events"]
    assert [e["layer"] for e in ev] == [40, 47, 66, 73]
    assert [e["colour"] for e in ev] == ["#ae8301", "#6c4938", "#ae8301", "#6c4938"]
    times = [e["in_s"] for e in ev]
    assert times == sorted(times)


def test_plate_name_in_snapshot():
    a = analysis.analyze_lines([b"; PLATE_NAME = sack collar - white rope\n"])
    assert tracker.LiveJob("x.gcode", analysis=a).snapshot("idle")["plate_name"] == "sack collar - white rope"


def test_filament_through_a_print(cat):
    job = tracker.LiveJob("cat.gcode", analysis=cat)
    ev1, ev2 = cat["swaps"]["events"]

    def fil(**kw):
        f = job.snapshot(**kw)["filament"]
        return f["name"], f["colour"], f["when"]

    assert fil(state="idle") == ("Insignia - White", "#FFFFFF", "first")
    assert job.snapshot("idle")["filament"]["type"] == "PLA"
    assert fil(state="printing", filepos=cat["layers"]["offsets"][50]) == ("Insignia - White", "#FFFFFF", "now")
    job.on_swap_sent()
    assert fil(state="paused", filepos=line_end(cat, ev1["offset"]) + 40) == ("Comgrow - Red", "#ff0000", "loading")
    job.on_motion_sent()
    assert fil(state="printing", filepos=line_end(cat, ev1["offset"]) + 400) == ("Comgrow - Red", "#ff0000", "now")
    assert fil(state="printing", filepos=line_end(cat, ev2["offset"]) + 400) == ("Insignia - White", "#FFFFFF", "now")
    assert fil(state="done") == ("Insignia - White", "#FFFFFF", "last")


def test_no_filament_info():
    s = tracker.LiveJob("x.gcode", analysis=analysis.analyze_lines([b"G1 X1 E1\n"])).snapshot("idle")
    assert s["filament"] is None
