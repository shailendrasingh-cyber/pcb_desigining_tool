import math

import pytest
from pydantic import ValidationError

from pypcb.footprints import all_footprints, dip
from pypcb.geometry import pad_shape
from pypcb.history import UndoStack
from pypcb.models import Board, Footprint, Pad, Project

LIB = all_footprints()


def test_refs_increment_and_rename_rules():
    p = Project(name="t")
    r1, r2 = p.add_component(LIB["R_0603"], 0, 0), p.add_component(LIB["R_0603"], 5, 0)
    u1 = p.add_component(LIB["DIP-8"], 10, 10)
    assert (r1.ref, r2.ref, u1.ref) == ("R1", "R2", "U1")
    with pytest.raises(ValueError):
        p.rename("R2", "R1")
    p.rename("R2", "R9")
    assert p.add_component(LIB["R_0805"], 0, 0).ref == "R10"


def test_through_hole_requires_drill_and_polygon_points():
    with pytest.raises(ValidationError):
        Pad(number="1", width=1, height=1, type="thru_hole")
    with pytest.raises(ValidationError):
        Pad(number="1", shape="polygon", width=1, height=1, polygon=[(0, 0), (1, 1)])


def test_pad_rotation_and_mirror():
    pad = Pad(number="1", x=1.0, y=0.0, width=1, height=1)
    c = pad_shape(pad, rotation=90).centroid
    assert (round(c.x, 9), round(c.y, 9)) == (0.0, 1.0)
    assert round(pad_shape(pad, mirror=True).centroid.x, 9) == -1.0
    c = pad_shape(pad, dx=10, dy=5).centroid
    assert (round(c.x, 9), round(c.y, 9)) == (11.0, 5.0)


def test_oval_and_polygon_areas():
    oval = pad_shape(Pad(number="1", shape="oval", width=2.0, height=1.0))
    assert oval.bounds == pytest.approx((-1.0, -0.5, 1.0, 0.5), abs=1e-6)
    assert oval.area == pytest.approx(0.25 * math.pi + 1.0, rel=0.01)
    tri = pad_shape(Pad(number="1", shape="polygon", width=1, height=1, polygon=[(0, 0), (1, 0), (0, 1)]))
    assert tri.area == pytest.approx(0.5)


def test_dip_numbering_geometry():
    fp = dip(8)
    assert len(fp.pads) == 8 and fp.pads[0].shape == "rect"
    p1, p4, p5, p8 = (next(p for p in fp.pads if p.number == n) for n in "1458")
    assert p4.y - p1.y == pytest.approx(3 * 2.54) and p5.y == pytest.approx(p4.y) and p8.y == pytest.approx(p1.y)
    assert p5.x - p1.x == pytest.approx(7.62)


def test_library_is_honestly_labelled():
    assert all(not f.verified for f in LIB.values())
    assert all(f.courtyard for f in LIB.values())
    assert LIB["LED_THT_5mm_P2.54mm"].pads[0].label == "A (+)"
    assert LIB["LED_THT_5mm_P2.54mm"].pads[1].label == "K (-)"
    assert [pad.label for pad in LIB["Battery_2P_5.08mm"].pads] == ["+", "-"]
    assert LIB["R_Axial_P10.16mm"].pads[0].width > LIB["R_0603"].pads[0].width
    assert LIB["Arduino_Uno_R3_Analog_1x6"].pads[-1].label == "A5"
    pinout = LIB["Arduino_Uno_R3_Full_Pinout_Reference"]
    assert len(pinout.pads) == 32
    assert {pad.label for pad in pinout.pads} >= {
        "D0", "D13", "A0", "A5", "IOREF", "RESET", "3V3", "5V", "VIN", "GND", "AREF", "SDA", "SCL"
    }


def test_undo_redo():
    p, st = Project(name="t"), UndoStack()
    st.checkpoint(p)
    p.add_component(LIB["R_0603"], 1, 1)
    q = st.undo(p)
    assert q.components == []
    assert len(st.redo(q).components) == 1
    assert UndoStack().undo(Project(name="x")) is None


def test_pad_net_assignment_validates_pads_and_prunes_unused_nets():
    p = Project(name="net-test")
    p.add_component(LIB["R_0603"], 0, 0)
    p.assign_pad("R1", "1", "SIGNAL")
    assert p.get("R1").pad_nets == {"1": "SIGNAL"}
    assert p.nets == ["SIGNAL"]
    with pytest.raises(KeyError):
        p.assign_pad("R1", "missing", "SIGNAL")
    p.assign_pad("R1", "1", None)
    assert p.get("R1").pad_nets == {}
    assert p.nets == []
