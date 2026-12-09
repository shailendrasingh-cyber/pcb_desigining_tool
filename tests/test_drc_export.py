import pytest

from pypcb.drc import check
from pypcb.footprints import all_footprints
from pypcb.kicad_export import export_kicad_pcb
from pypcb.models import Board, Footprint, Pad, Project, Track, Via


def test_drc_reports_width_drill_and_board_edge_violations():
    project = Project(name="rules", board=Board(width=20, height=20))
    project.tracks.append(Track(layer="F.Cu", width=0.1, x1=2, y1=2, x2=8, y2=2))
    project.tracks.append(Track(layer="F.Cu", width=0.25, x1=2, y1=0.15, x2=8, y2=0.15))
    project.tracks.append(Track(layer="F.Cu", width=0.25, x1=12, y1=19, x2=18, y2=21))
    project.vias.append(Via(x=10, y=10, drill=0.2, diameter=0.6))

    report = check(project)

    assert {issue.code for issue in report.errors} >= {
        "min-track-width", "min-drill", "edge-clearance", "board-edge"
    }


def test_drc_uses_board_origin_and_warns_for_unrouted_nets():
    project = Project(name="origin", board=Board(width=30, height=20, origin=(10, 20)))
    project.tracks.append(Track(layer="F.Cu", width=0.25, x1=12, y1=25, x2=15, y2=25))

    assert check(project).passed

    project = Project(name="unrouted", board=Board(width=40, height=30))
    resistor = all_footprints()["R_0603"]
    first = project.add_component(resistor, 8, 10)
    second = project.add_component(resistor, 30, 10)
    project.assign_pad(first.ref, "1", "SIGNAL")
    project.assign_pad(second.ref, "1", "SIGNAL")

    report = check(project)

    assert [issue.code for issue in report.warnings] == ["unrouted-net"]
    assert report.passed


def test_drc_finds_short_between_differently_netted_pads():
    project = Project(name="short")
    footprint = Footprint(
        name="SinglePad",
        pads=[Pad(number="1", width=1, height=1)],
    )
    first = project.add_component(footprint, 10, 10)
    second = project.add_component(footprint, 10, 10)
    project.assign_pad(first.ref, "1", "GND")
    project.assign_pad(second.ref, "1", "VCC")

    report = check(project)

    assert any(issue.code == "short-circuit" for issue in report.errors)


def _assert_balanced_sexpressions(text: str) -> None:
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            assert depth >= 0
    assert not in_string
    assert depth == 0


def test_kicad_export_contains_board_layers_nets_pads_tracks_and_vias(tmp_path):
    project = Project(name="Export", board=Board(width=40, height=30, origin=(2, 3)))
    footprint = Footprint(
        name="CustomPad",
        pads=[
            Pad(
                number="1",
                label='A "positive"',
                shape="polygon",
                width=1,
                height=1,
                polygon=[(-0.5, -0.5), (0.5, -0.5), (0, 0.5)],
            ),
            Pad(number="2", shape="circle", width=1, height=1, drill=0.5, type="npth"),
        ],
    )
    component = project.add_component(footprint, 10, 10)
    project.assign_pad(component.ref, "1", "SIG")
    project.tracks.append(Track(net="SIG", layer="B.Cu", width=0.25, x1=10, y1=10, x2=15, y2=10))
    project.vias.append(Via(net="SIG", x=15, y=10, drill=0.3, diameter=0.6))
    path = tmp_path / "board.kicad_pcb"

    warnings = export_kicad_pcb(project, path)
    result = path.read_text(encoding="utf-8")

    _assert_balanced_sexpressions(result)
    assert warnings == ["CustomPad is marked unverified."]
    assert '(2 "B.Cu" signal)' in result
    assert '(25 "Edge.Cuts" user)' in result
    assert '(net 1 "SIG")' in result
    assert '(pad "1" smd custom' in result
    assert '(primitives (gr_poly' in result
    assert '(pad "2" np_thru_hole circle' in result
    assert '(layers "*.Cu" "*.Mask")' in result
    assert '(segment (start 10 10) (end 15 10)' in result
    assert '(via (at 15 10)' in result
    assert '(start 2 3)' in result
    assert 'A \\"positive\\"' in result


def test_kicad_export_rejects_unknown_assigned_pad(tmp_path):
    project = Project(name="bad")
    component = project.add_component(all_footprints()["R_0603"], 10, 10)
    component.pad_nets["missing"] = "SIG"

    with pytest.raises(ValueError, match="unknown pads"):
        export_kicad_pcb(project, tmp_path / "bad.kicad_pcb")
