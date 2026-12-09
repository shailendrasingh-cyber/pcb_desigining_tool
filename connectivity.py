"""Copper connectivity analysis: which copper touches which, shorts, and unrouted connections (airwires)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

from pypcb.geometry import comp_pad_shape, pad_center, pad_layers
from pypcb.models import Project

Pt = Tuple[float, float]


@dataclass
class _Item:
    kind: str
    geom: object
    layers: Set[str]
    net: Optional[str]
    label: str
    center: Pt


@dataclass
class Short:
    nets: Tuple[str, ...]
    where: Pt
    detail: str


@dataclass
class Airwire:
    net: str
    a: Pt
    b: Pt
    a_label: str
    b_label: str


@dataclass
class NetStatus:
    pads: int
    groups: int


@dataclass
class Report:
    shorts: List[Short]
    airwires: List[Airwire]
    nets: Dict[str, NetStatus]

    @property
    def fully_connected(self) -> bool:
        """True only if no shorts, no unrouted connections and at least one multi-pad net exists."""
        return not self.shorts and not self.airwires and any(s.pads > 1 for s in self.nets.values())


def _items(project: Project) -> List[_Item]:
    items: List[_Item] = []
    for comp in project.components:
        for pad in project.footprints[comp.footprint].pads:
            layers = pad_layers(pad, comp.layer)
            if layers:
                items.append(_Item("pad", comp_pad_shape(comp, pad), layers, comp.pad_nets.get(pad.number),
                                   f"{comp.ref}-{pad.number}",
                                   pad_center(pad, comp.rotation, comp.mirrored, comp.x, comp.y)))
    for t in project.tracks:
        pts = [(t.x1, t.y1), (t.x2, t.y2)]
        geom = LineString(pts) if math.hypot(t.x2 - t.x1, t.y2 - t.y1) > 1e-9 else Point(pts[0])
        items.append(_Item("track", geom.buffer(t.width / 2), {t.layer}, t.net, "track",
                           ((t.x1 + t.x2) / 2, (t.y1 + t.y2) / 2)))
    for v in project.vias:
        items.append(_Item("via", Point(v.x, v.y).buffer(v.diameter / 2), {"F.Cu", "B.Cu"}, v.net, "via", (v.x, v.y)))
    return items


def analyze(project: Project) -> Report:
    items = _items(project)
    n = len(items)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    if n:
        tree = STRtree([it.geom for it in items])
        for i, it in enumerate(items):
            for j in tree.query(it.geom, predicate="intersects"):
                j = int(j)
                if j > i and it.layers & items[j].layers:
                    parent[find(j)] = find(i)

    groups: Dict[int, List[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    shorts: List[Short] = []
    for members in groups.values():
        nets = sorted({items[i].net for i in members if items[i].net})
        if len(nets) > 1:
            parts = []
            for net in nets:
                labels = [items[i].label for i in members if items[i].net == net and items[i].kind == "pad"][:3]
                parts.append(f"{net} ({', '.join(labels) or 'tracks'})")
            first_b = next(i for i in members if items[i].net == nets[1])
            shorts.append(Short(tuple(nets), items[first_b].center, "; ".join(parts)))

    pads_by_net: Dict[str, List[int]] = {}
    for i, it in enumerate(items):
        if it.kind == "pad" and it.net:
            pads_by_net.setdefault(it.net, []).append(i)

    status: Dict[str, NetStatus] = {name: NetStatus(0, 0) for name in project.nets}
    airwires: List[Airwire] = []
    for net, pad_idx in pads_by_net.items():
        by_group: Dict[int, List[int]] = {}
        for i in pad_idx:
            by_group.setdefault(find(i), []).append(i)
        status[net] = NetStatus(len(pad_idx), len(by_group))
        if len(by_group) > 1:  # minimum spanning tree between groups (Prim)
            roots = list(by_group)
            joined, rest = {roots[0]}, set(roots[1:])
            while rest:
                best = None
                for ga in joined:
                    for gb in rest:
                        for ia in by_group[ga]:
                            for ib in by_group[gb]:
                                d = math.dist(items[ia].center, items[ib].center)
                                if best is None or d < best[0]:
                                    best = (d, ia, ib, gb)
                _, ia, ib, gb = best
                airwires.append(Airwire(net, items[ia].center, items[ib].center, items[ia].label, items[ib].label))
                joined.add(gb)
                rest.discard(gb)
    return Report(shorts, airwires, status)
