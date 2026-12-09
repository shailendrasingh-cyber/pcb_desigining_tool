"""Basic PCB design-rule checks for copper connectivity and manufacturing limits."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from shapely.geometry import LineString, Point, box
from shapely.strtree import STRtree

from . import connectivity
from .geometry import comp_pad_shape, pad_layers
from .models import Project


@dataclass(frozen=True)
class DRCIssue:
    severity: Literal["Error", "Warning"]
    code: str
    message: str
    location: tuple[float, float] | None = None


@dataclass
class DRCReport:
    issues: list[DRCIssue]

    @property
    def errors(self) -> list[DRCIssue]:
        return [issue for issue in self.issues if issue.severity == "Error"]

    @property
    def warnings(self) -> list[DRCIssue]:
        return [issue for issue in self.issues if issue.severity == "Warning"]

    @property
    def passed(self) -> bool:
        return not self.errors

    def format(self) -> str:
        if not self.issues:
            return "DRC passed: no issues found by the available checks."
        lines = [f"DRC: {len(self.errors)} error(s), {len(self.warnings)} warning(s)."]
        for issue in self.issues:
            where = f" at ({issue.location[0]:.3f}, {issue.location[1]:.3f}) mm" if issue.location else ""
            lines.append(f"{issue.severity} [{issue.code}]{where}: {issue.message}")
        return "\n".join(lines)


@dataclass
class _Copper:
    label: str
    net: str | None
    layers: set[str]
    geometry: object


def _copper_items(project: Project) -> list[_Copper]:
    items: list[_Copper] = []
    for component in project.components:
        footprint = project.footprints[component.footprint]
        for pad in footprint.pads:
            layers = pad_layers(pad, component.layer)
            if layers:
                items.append(_Copper(
                    f"{component.ref}-{pad.number}", component.pad_nets.get(pad.number),
                    layers, comp_pad_shape(component, pad),
                ))
    for index, track in enumerate(project.tracks, start=1):
        line = LineString([(track.x1, track.y1), (track.x2, track.y2)])
        items.append(_Copper(
            f"track {index}", track.net, {track.layer}, line.buffer(track.width / 2),
        ))
    for index, via in enumerate(project.vias, start=1):
        items.append(_Copper(
            f"via {index}", via.net, {"F.Cu", "B.Cu"}, Point(via.x, via.y).buffer(via.diameter / 2),
        ))
    return items


def check(project: Project) -> DRCReport:
    issues: list[DRCIssue] = []
    minimum_width = project.rule("min_track_width")
    minimum_clearance = max(0.0, project.rule("min_clearance"))
    edge_clearance = max(0.0, project.rule("board_edge_clearance"))
    minimum_drill = project.rule("min_drill")

    for index, track in enumerate(project.tracks, start=1):
        if track.width + 1e-9 < minimum_width:
            issues.append(DRCIssue(
                "Error", "min-track-width",
                f"Track {index} is {track.width:.3f} mm wide; minimum is {minimum_width:.3f} mm.",
                ((track.x1 + track.x2) / 2, (track.y1 + track.y2) / 2),
            ))
    for index, via in enumerate(project.vias, start=1):
        if via.drill + 1e-9 < minimum_drill:
            issues.append(DRCIssue(
                "Error", "min-drill",
                f"Via {index} drill is {via.drill:.3f} mm; minimum is {minimum_drill:.3f} mm.",
                (via.x, via.y),
            ))
    for component in project.components:
        for pad in project.footprints[component.footprint].pads:
            if 0 < pad.drill and pad.drill + 1e-9 < minimum_drill:
                issues.append(DRCIssue(
                    "Error", "min-drill",
                    f"Pad {component.ref}-{pad.number} drill is {pad.drill:.3f} mm; "
                    f"minimum is {minimum_drill:.3f} mm.",
                    (component.x, component.y),
                ))

    origin_x, origin_y = project.board.origin
    board = box(origin_x, origin_y, origin_x + project.board.width, origin_y + project.board.height)
    copper = _copper_items(project)
    for item in copper:
        if not board.covers(item.geometry):
            issues.append(DRCIssue(
                "Error", "board-edge",
                f"{item.label} extends outside the {project.board.width:g} x {project.board.height:g} mm board.",
            ))
        distance = board.boundary.distance(item.geometry)
        if board.covers(item.geometry) and distance + 1e-9 < edge_clearance:
            issues.append(DRCIssue(
                "Error", "edge-clearance",
                f"{item.label} is {distance:.3f} mm from the board edge; "
                f"minimum is {edge_clearance:.3f} mm.",
            ))

    if copper and minimum_clearance > 0:
        tree = STRtree([item.geometry for item in copper])
        for i, item in enumerate(copper):
            for candidate in tree.query(item.geometry.buffer(minimum_clearance), predicate="intersects"):
                j = int(candidate)
                other = copper[j]
                if j <= i or not item.layers.intersection(other.layers):
                    continue
                if item.net is not None and item.net == other.net:
                    continue
                distance = item.geometry.distance(other.geometry)
                if distance + 1e-9 < minimum_clearance:
                    point = item.geometry.intersection(other.geometry)
                    location = (point.centroid.x, point.centroid.y) if not point.is_empty else None
                    issues.append(DRCIssue(
                        "Error", "clearance",
                        f"{item.label} and {other.label} are {distance:.3f} mm apart "
                        f"on a shared copper layer; minimum is {minimum_clearance:.3f} mm.",
                        location,
                    ))

    report = connectivity.analyze(project)
    for short in report.shorts:
        issues.append(DRCIssue(
            "Error", "short-circuit",
            f"Copper shorts nets {', '.join(short.nets)} ({short.detail}).",
            short.where,
        ))
    for wire in report.airwires:
        issues.append(DRCIssue(
            "Warning", "unrouted-net",
            f"Net {wire.net} has an unrouted connection: {wire.a_label} to {wire.b_label}.",
            wire.a,
        ))
    return DRCReport(issues)
