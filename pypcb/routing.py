"""Manual routing helpers with atomic short-circuit validation."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from shapely.geometry import LineString, Point

from . import connectivity
from .geometry import comp_pad_shape, pad_layers
from .models import Project, Track, Via

Point2D = tuple[float, float]


@dataclass
class Segment:
    layer: str
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass
class RouteDraft:
    width: float
    start: Point2D
    segments: list[Segment] = field(default_factory=list)
    vias: list[Point2D] = field(default_factory=list)

    @property
    def end(self) -> Point2D:
        if self.segments:
            last = self.segments[-1]
            return last.x2, last.y2
        return self.start


@dataclass
class RouteResult:
    ok: bool
    message: str
    net: str | None = None


def dogleg(start: Point2D, end: Point2D) -> list[Point2D]:
    """Return intermediate points for an orthogonal/45-degree route."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    ax, ay = abs(dx), abs(dy)
    if ax < 1e-9 or ay < 1e-9 or abs(ax - ay) < 1e-9:
        return [end]
    distance = min(ax, ay)
    sx, sy = (1 if dx > 0 else -1), (1 if dy > 0 else -1)
    corner = (start[0] + sx * (ax - distance), start[1]) if ax > ay else (
        start[0], start[1] + sy * (ay - distance)
    )
    return [corner, end]


def hit_pad(project: Project, x: float, y: float, layer: str | None = None):
    point = Point(x, y)
    for comp in reversed(project.components):
        for pad in project.footprints[comp.footprint].pads:
            layers = pad_layers(pad, comp.layer)
            if layers and (layer is None or layer in layers) and comp_pad_shape(comp, pad).covers(point):
                return comp, pad
    return None


def probe(project: Project, x: float, y: float, layer: str | None = None):
    hit = hit_pad(project, x, y, layer)
    if hit:
        comp, pad = hit
        return comp.pad_nets.get(pad.number), (comp.ref, pad.number)
    point = Point(x, y)
    for via in project.vias:
        if (x - via.x) ** 2 + (y - via.y) ** 2 <= (via.diameter / 2) ** 2 + 1e-9:
            return via.net, None
    for track in project.tracks:
        if (layer is None or track.layer == layer) and LineString(
            [(track.x1, track.y1), (track.x2, track.y2)]
        ).distance(point) <= track.width / 2 + 1e-6:
            return track.net, None
    return None, None


def commit_route(project: Project, draft: RouteDraft) -> RouteResult:
    segments = [
        segment for segment in draft.segments
        if math.hypot(segment.x2 - segment.x1, segment.y2 - segment.y1) > 1e-9
    ]
    if not segments:
        return RouteResult(False, "Nothing to route: no track segments were drawn.")
    start_net, start_pad = probe(project, *draft.start)
    end_net, end_pad = probe(project, *draft.end)
    if start_net and end_net and start_net != end_net:
        return RouteResult(False, f"Route rejected: it would connect net '{start_net}' to net '{end_net}'.")
    net = start_net or end_net
    pads = [pad for pad in (start_pad, end_pad) if pad]
    if net is None and pads:
        net = f"Net-({pads[0][0]}-{pads[0][1]})"

    old_tracks, old_vias, old_nets = list(project.tracks), list(project.vias), list(project.nets)
    old_pad_nets = {comp.ref: dict(comp.pad_nets) for comp in project.components}
    shorts_before = {short.nets for short in connectivity.analyze(project).shorts}
    try:
        if net:
            project.ensure_net(net)
            for ref, number in pads:
                project.get(ref).pad_nets.setdefault(number, net)
        project.tracks.extend(
            Track(net=net, layer=segment.layer, width=draft.width,
                  x1=segment.x1, y1=segment.y1, x2=segment.x2, y2=segment.y2)
            for segment in segments
        )
        project.vias.extend(
            Via(net=net, x=x, y=y, drill=project.rule("via_drill"), diameter=project.rule("via_diameter"))
            for x, y in draft.vias
        )
        new_shorts = [short for short in connectivity.analyze(project).shorts if short.nets not in shorts_before]
        if new_shorts:
            short = new_shorts[0]
            project.tracks, project.vias, project.nets = old_tracks, old_vias, old_nets
            for comp in project.components:
                comp.pad_nets = old_pad_nets[comp.ref]
            return RouteResult(False, f"Route rejected: it would short {' and '.join(short.nets)} ({short.detail}).")
    except Exception:
        project.tracks, project.vias, project.nets = old_tracks, old_vias, old_nets
        for comp in project.components:
            comp.pad_nets = old_pad_nets[comp.ref]
        raise
    return RouteResult(
        True, f"Routed {len(segments)} segment(s), {len(draft.vias)} via(s) on net "
              f"{net if net else '(unassigned - no pad at either end)'}.", net,
    )
