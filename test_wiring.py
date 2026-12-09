import pytest

from pypcb import connectivity, db, routing
from pypcb.footprints import all_footprints
from pypcb.geometry import pad_center
from pypcb.models import Project, Track
from pypcb.routing import RouteDraft, Segment, commit_route, dogleg, hit_pad

LIB = all_footprints()


def pc(proj, ref, num):
    c = proj.get(ref)
    pad = next(p for p in proj.footprints[c.footprint].pads if p.number == num)
    return pad_center(pad, c.rotation, c.mirrored, c.x, c.y)


def two_resistors(layer2="F.Cu"):
    p = Project(name="w")
    p.add_component(LIB["R_0805"], 10, 10)
    p.add_component(LIB["R_0805"], 20, 10, layer2)
    return p


def straight(p, a, b, layer="F.Cu", w=0.25):
    return RouteDraft(width=w, start=a, segments=[Segment(layer, *a, *b)])


def test_dogleg_is_45_degree_only():
    assert dogleg((0, 0), (5, 0)) == [(5, 0)]
    assert dogleg((0, 0), (3, 3)) == [(3, 3)]
    mid, end = dogleg((0, 0), (10, 4))
    assert mid == (6, 0) and end == (10, 4)
    mid, end = dogleg((0, 0), (-2, -9))
    assert mid == (0, -7) and end == (-2, -9)


def test_hit_pad_and_layer_filter():
    p = two_resistors("B.Cu")
    c = pc(p, "R1", "2")
    assert hit_pad(p, *c)[1].number == "2"
    assert hit_pad(p, *c, layer="B.Cu") is None  # R1 SMD pad is on F.Cu
    assert hit_pad(p, 15, 10) is None


def test_unassigned_pads_have_no_connectivity_claims():
    rep = connectivity.analyze(two_resistors())
    assert rep.shorts == [] and rep.airwires == [] and not rep.fully_connected


def test_manual_net_assignment_creates_airwire_until_routed():
    p = two_resistors()
    p.assign_pad("R1", "2", "SIG")
    p.assign_pad("R2", "1", "SIG")
    rep = connectivity.analyze(p)
    assert len(rep.airwires) == 1 and rep.nets["SIG"].groups == 2 and not rep.fully_connected
    a, b = pc(p, "R1", "2"), pc(p, "R2", "1")
    assert (rep.airwires[0].a, rep.airwires[0].b) in ((a, b), (b, a))
    res = commit_route(p, straight(p, a, b))
    assert res.ok and res.net == "SIG"
    rep = connectivity.analyze(p)
    assert rep.airwires == [] and rep.shorts == [] and rep.fully_connected


def test_route_pad_to_pad_autonames_net_and_assigns_pads():
    p = two_resistors()
    a, b = pc(p, "R1", "2"), pc(p, "R2", "1")
    res = commit_route(p, straight(p, a, b))
    assert res.ok and res.net == "Net-(R1-2)"
    assert p.get("R1").pad_nets["2"] == p.get("R2").pad_nets["1"] == "Net-(R1-2)"
    assert len(p.tracks) == 1 and p.tracks[0].net == "Net-(R1-2)"


def test_route_between_different_nets_is_refused_and_project_untouched():
    p = two_resistors()
    p.assign_pad("R1", "2", "A")
    p.assign_pad("R2", "1", "B")
    before = p.model_dump()
    res = commit_route(p, straight(p, pc(p, "R1", "2"), pc(p, "R2", "1")))
    assert not res.ok and "'A'" in res.message and "'B'" in res.message
    assert p.model_dump() == before


def test_route_creating_short_is_rolled_back():
    p = two_resistors()
    p.add_component(LIB["R_0805"], 15, 10)  # R3 sits in the way
    p.assign_pad("R3", "1", "OTHER")
    p.assign_pad("R3", "2", "OTHER2")
    before = p.model_dump()
    res = commit_route(p, straight(p, pc(p, "R1", "2"), pc(p, "R2", "1")))
    assert not res.ok and "short" in res.message.lower()
    assert p.model_dump() == before and p.tracks == []


def test_via_connects_top_and_bottom_smd_pads():
    p = two_resistors("B.Cu")
    a, b = pc(p, "R1", "2"), pc(p, "R2", "1")
    d = RouteDraft(width=0.25, start=a, segments=[Segment("F.Cu", *a, 15, 10), Segment("B.Cu", 15, 10, *b)], vias=[(15, 10)])
    assert commit_route(p, d).ok
    assert len(p.vias) == 1 and p.vias[0].net == p.tracks[0].net
    assert connectivity.analyze(p).fully_connected
    # without the via the layers are NOT connected
    q = two_resistors("B.Cu")
    d = RouteDraft(width=0.25, start=a, segments=[Segment("F.Cu", *a, 15, 10), Segment("B.Cu", 15, 10, *b)])
    assert commit_route(q, d).ok
    rep = connectivity.analyze(q)
    assert len(rep.airwires) == 1 and not rep.fully_connected


def test_through_hole_pads_join_either_layer():
    p = Project(name="t")
    p.add_component(LIB["DIP-8"], 30, 30)
    p.add_component(LIB["Header_1x04_P2.54mm"], 50, 20)
    a, b = pc(p, "U1", "8"), pc(p, "J1", "1")
    d = RouteDraft(width=0.3, start=a, segments=[Segment("B.Cu", *a, a[0], b[1]), Segment("B.Cu", a[0], b[1], *b)])
    assert commit_route(p, d).ok and connectivity.analyze(p).fully_connected


def test_moving_a_component_breaks_connectivity_truthfully():
    p = two_resistors()
    assert commit_route(p, straight(p, pc(p, "R1", "2"), pc(p, "R2", "1"))).ok
    p.get("R2").y += 5
    rep = connectivity.analyze(p)
    assert len(rep.airwires) == 1 and not rep.fully_connected


def test_three_pad_net_needs_two_airwires():
    p = Project(name="t")
    for x in (10, 20, 30):
        p.add_component(LIB["R_0805"], x, 10)
    for r in ("R1", "R2", "R3"):
        p.assign_pad(r, "1", "GND")
    rep = connectivity.analyze(p)
    assert len(rep.airwires) == 2 and rep.nets["GND"].pads == 3


def test_wiring_persists_through_sqlite(tmp_path):
    p = two_resistors("B.Cu")
    a, b = pc(p, "R1", "2"), pc(p, "R2", "1")
    d = RouteDraft(width=0.4, start=a, segments=[Segment("F.Cu", *a, 15, 10), Segment("B.Cu", 15, 10, *b)], vias=[(15, 10)])
    assert commit_route(p, d).ok
    p.assign_pad("R1", "1", "VCC")
    c = db.connect(tmp_path / "w.db")
    db.migrate(c)
    db.save_project(c, p)
    db.save_project(c, p)  # re-save must not duplicate wiring
    q = db.load_project(c, "w")
    assert q.model_dump() == p.model_dump()
    assert c.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 2
    assert c.execute("SELECT COUNT(*) FROM vias").fetchone()[0] == 1
    assert db.integrity_check(c) == []
    c.close()
