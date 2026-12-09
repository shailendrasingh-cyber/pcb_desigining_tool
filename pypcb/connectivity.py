"""Copper connectivity analysis, shorts, and unrouted connections (airwires)."""
from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

from .geometry import comp_pad_shape, pad_center, pad_layers
from .models import Project

Point2D = tuple[float, float]


@dataclass
class _Item:
    kind: str
    geom: object
    layers: set[str]
    net: str | None
    label: str
    center: Point2D


@dataclass
class Short:
    nets: tuple[str, ...]
    where: Point2D
    detail: str


@dataclass
class Airwire:
    net: str
    a: Point2D
    b: Point2D
    a_label: str
    b_label: str


@dataclass
class NetStatus:
    pads: int
    groups: int


@dataclass
class Report:
    shorts: list[Short]
    airwires: list[Airwire]
    nets: dict[str, NetStatus]

    @property
    def fully_connected(self) -> bool:
        return not self.shorts and not self.airwires and any(
            status.pads > 1 for status in self.nets.values()
        )


def _items(project: Project) -> list[_Item]:
    items: list[_Item] = []
    for comp in project.components:
        for pad in project.footprints[comp.footprint].pads:
            layers = pad_layers(pad, comp.layer)
            if layers:
                items.append(_Item(
                    "pad", comp_pad_shape(comp, pad), layers, comp.pad_nets.get(pad.number),
                    f"{comp.ref}-{pad.number}",
                    pad_center(pad, comp.rotation, comp.mirrored, comp.x, comp.y),
                ))
    for track in project.tracks:
        points = [(track.x1, track.y1), (track.x2, track.y2)]
        line = LineString(points) if math.dist(*points) > 1e-9 else Point(points[0])
        items.append(_Item(
            "track", line.buffer(track.width / 2), {track.layer}, track.net, "track",
            ((track.x1 + track.x2) / 2, (track.y1 + track.y2) / 2),
        ))
    for via in project.vias:
        items.append(_Item(
            "via", Point(via.x, via.y).buffer(via.diameter / 2), {"F.Cu", "B.Cu"},
            via.net, "via", (via.x, via.y),
        ))
    return items


def analyze(project: Project) -> Report:
    items = _items(project)
    parent = list(range(len(items)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    if items:
        tree = STRtree([item.geom for item in items])
        for i, item in enumerate(items):
            for candidate in tree.query(item.geom, predicate="intersects"):
                j = int(candidate)
                if j > i and item.layers & items[j].layers:
                    parent[find(j)] = find(i)

    groups: dict[int, list[int]] = {}
    for index in range(len(items)):
        groups.setdefault(find(index), []).append(index)

    shorts: list[Short] = []
    for members in groups.values():
        nets = sorted({items[index].net for index in members if items[index].net})
        if len(nets) > 1:
            details = []
            for net in nets:
                labels = [
                    items[index].label for index in members
                    if items[index].net == net and items[index].kind == "pad"
                ][:3]
                details.append(f"{net} ({', '.join(labels) or 'tracks'})")
            first = next(index for index in members if items[index].net == nets[1])
            shorts.append(Short(tuple(nets), items[first].center, "; ".join(details)))

    pads_by_net: dict[str, list[int]] = {}
    for index, item in enumerate(items):
        if item.kind == "pad" and item.net:
            pads_by_net.setdefault(item.net, []).append(index)

    status = {name: NetStatus(0, 0) for name in project.nets}
    airwires: list[Airwire] = []
    for net, pad_indices in pads_by_net.items():
        by_group: dict[int, list[int]] = {}
        for index in pad_indices:
            by_group.setdefault(find(index), []).append(index)
        status[net] = NetStatus(len(pad_indices), len(by_group))
        if len(by_group) > 1:
            roots = list(by_group)
            joined, remaining = {roots[0]}, set(roots[1:])
            while remaining:
                best: tuple[float, int, int, int] | None = None
                for group_a in joined:
                    for group_b in remaining:
                        for item_a in by_group[group_a]:
                            for item_b in by_group[group_b]:
                                distance = math.dist(items[item_a].center, items[item_b].center)
                                if best is None or distance < best[0]:
                                    best = (distance, item_a, item_b, group_b)
                if best is None:
                    break
                _, item_a, item_b, group_b = best
                airwires.append(Airwire(
                    net, items[item_a].center, items[item_b].center,
                    items[item_a].label, items[item_b].label,
                ))
                joined.add(group_b)
                remaining.remove(group_b)
    return Report(shorts, airwires, status)
