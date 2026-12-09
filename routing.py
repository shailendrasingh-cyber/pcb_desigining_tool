"""Manual routing engine: hit-testing, 45-degree dog-leg, and atomic commit of a routed draft."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from shapely.geometry import LineString, Point

from pypcb import connectivity
from pypcb.geometry import comp_pad_shape, pad_layers
from pypcb.models import Project, Track, Via

Pt = Tuple[float, float]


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
    start: Pt
    segments: List[Segment] = field(default_factory=list)
    vias: List[Pt] = field(default_factory=list)

    @property
    def end(self) -> Pt:
        return (self.segments[-1].x2, self.segments[-1].y2) if self.segments else self.start


@dataclass
class RouteResult:
    ok: bool
    message: str
    net: Optional[str] = None


def dogleg(p0: Pt, p1: Pt) -> List[Pt]:
    """Points to travel from p0 to p1 using only 0/45/90-degree segments."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    ax, ay = abs(dx), abs(dy)
    if ax < 1e-9 or ay < 1e-9 or abs(ax - ay) < 1e-9:
        return [p1]
    d = min(ax, ay)
    sx, sy = (1 if dx > 0 else -1), (1 if dy > 0 else -1)
    mid = (p0[0] + sx * (ax - d), p0[1]) if ax > ay else (p0[0], p0[1] + sy * (ay - d))
    return [mid, p1]


def hit_pad(project: Project, x: float, y: float, layer: Optional[str] = None):
    """(component, pad) whose copper contains the point, optionally restricted to one layer."""
    pt = Point(x, y)
    for comp in reversed(project.components):
        for pad in project.footprints[comp.footprint].pads:
            lay = pad_layers(pad, comp.layer)
            if lay and (layer is None or layer in lay) and comp_pad_shape(comp, pad).contains(pt):
                return comp, pad
    return None


def probe(project: Project, x: float, y: float, layer: Optional[str] = None):
    """(net or None, (ref, pad) or None) of the copper at a point (pad, via, then track)."""
    h = hit_pad(project, x, y, layer)
    if h:
        comp, pad = h
        return comp.pad_nets.get(pad.number), (comp.ref, pad.number)
    for v in project.vias:
        if (x - v.x) ** 2 + (y - v.y) ** 2 <= (v.diameter / 2) ** 2 + 1e-9:
            return v.net, None
    pt = Point(x, y)
    for t in project.tracks:
        if (layer is None or t.layer == layer) and LineString([(t.x1, t.y1), (t.x2, t.y2)]).distance(pt) <= t.width / 2 + 1e-6:
            return t.net, None
    return None, None


def commit_route(project: Project, draft: RouteDraft) -> RouteResult:
    """Add the drafted tracks/vias to the project. Refuses (and leaves the project untouched) if the
    route would join two different nets or create a new short circuit."""
    segs = [s for s in draft.segments if math.hypot(s.x2 - s.x1, s.y2 - s.y1) > 1e-9]
    if not segs:
        return RouteResult(False, "Nothing to route: no track segments were drawn.")
    sn, sp = probe(project, *draft.start)
    en, ep = probe(project, *draft.end)
    if sn and en and sn != en:
        return RouteResult(False, f"Route rejected: it would connect net '{sn}' to net '{en}'.")
    net = sn or en
    pads = [p for p in (sp, ep) if p]
    saved = (list(project.tracks), list(project.vias), list(project.nets),
             {c.ref: dict(c.pad_nets) for c in project.components})
    before = {s.nets for s in connectivity.analyze(project).shorts}
    if net is None and pads:
        net = f"Net-({pads[0][0]}-{pads[0][1]})"
    if net:
        project.ensure_net(net)
        for ref, num in pads:
            project.get(ref).pad_nets.setdefault(num, net)
    for s in segs:
        project.tracks.append(Track(net=net, layer=s.layer, width=draft.width, x1=s.x1, y1=s.y1, x2=s.x2, y2=s.y2))
    for x, y in draft.vias:
        project.vias.append(Via(net=net, x=x, y=y, drill=project.rule("via_drill"), diameter=project.rule("via_diameter")))
    new = [s for s in connectivity.analyze(project).shorts if s.nets not in before]
    if new:
        project.tracks, project.vias, project.nets = saved[0], saved[1], saved[2]
        for c in project.components:
            c.pad_nets = saved[3][c.ref]
        return RouteResult(False, f"Route rejected: it would short {' and '.join(new[0].nets)} ({new[0].detail}).")
    return RouteResult(True, f"Routed {len(segs)} segment(s), {len(draft.vias)} via(s) on net "
                             f"{net if net else '(unassigned - no pad at either end)'}.", net)
