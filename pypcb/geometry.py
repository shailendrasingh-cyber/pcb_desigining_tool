"""Pad/footprint geometry (Shapely). Transform order: mirror (about Y axis) -> rotate -> translate."""
from __future__ import annotations

import math

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

from .models import Component, Footprint, Pad


def transform_point(x: float, y: float, rotation: float = 0.0, mirror: bool = False) -> tuple[float, float]:
    if mirror:
        x = -x
    a = math.radians(rotation)
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)


def pad_shape(pad: Pad, rotation: float = 0.0, mirror: bool = False, dx: float = 0.0, dy: float = 0.0) -> Polygon:
    """Copper outline of a pad in board coordinates."""
    w, h = pad.width, pad.height
    if pad.shape == "circle" or (pad.shape == "oval" and abs(w - h) < 1e-9):
        g = Point(0, 0).buffer(w / 2, 32)
    elif pad.shape == "rect":
        g = box(-w / 2, -h / 2, w / 2, h / 2)
    elif pad.shape == "oval":
        r = min(w, h) / 2
        d = abs(w - h) / 2
        line = LineString([(-d, 0), (d, 0)]) if w > h else LineString([(0, -d), (0, d)])
        g = line.buffer(r, 16)
    else:
        g = Polygon(pad.polygon)
    g = affinity.translate(g, pad.x, pad.y)
    if mirror:
        g = affinity.scale(g, xfact=-1, yfact=1, origin=(0, 0))
    if rotation:
        g = affinity.rotate(g, rotation, origin=(0, 0))
    return affinity.translate(g, dx, dy)


def footprint_bounds(fp: Footprint, rotation: float = 0.0, mirror: bool = False) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = fp.courtyard
    pts = [transform_point(x, y, rotation, mirror) for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def comp_pad_shape(comp: Component, pad: Pad) -> Polygon:
    """Return a component pad's copper geometry in board coordinates."""
    return pad_shape(pad, comp.rotation, comp.mirrored, comp.x, comp.y)


def pad_center(pad: Pad, rotation: float = 0.0, mirror: bool = False,
               dx: float = 0.0, dy: float = 0.0) -> tuple[float, float]:
    x, y = transform_point(pad.x, pad.y, rotation, mirror)
    return x + dx, y + dy


def pad_layers(pad: Pad, component_layer: str) -> set[str]:
    if pad.type == "npth":
        return set()
    if pad.type == "thru_hole" or pad.layer == "*.Cu":
        return {"F.Cu", "B.Cu"}
    return {component_layer}
