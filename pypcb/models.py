"""Core PCB data models. All dimensions are millimetres; rotation is degrees (clockwise on screen, Y down)."""
from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

CopperLayer = Literal["F.Cu", "B.Cu"]

DEFAULT_RULES: dict[str, float] = {
    # Editable defaults - NOT a substitute for your fabricator's capabilities.
    "min_track_width": 0.2,
    "min_clearance": 0.2,
    "board_edge_clearance": 0.3,
    "min_drill": 0.3,
    "default_track_width": 0.25,
    "via_drill": 0.3,
    "via_diameter": 0.6,
}


class Pad(BaseModel):
    """A footprint pad. For polygon pads width/height are the bounding box and `polygon` is relative to (x, y)."""

    number: str
    label: str = ""
    shape: Literal["rect", "circle", "oval", "polygon"] = "rect"
    x: float = 0.0
    y: float = 0.0
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    drill: float = Field(default=0.0, ge=0)
    type: Literal["smd", "thru_hole", "npth"] = "smd"
    layer: str = "F.Cu"  # "F.Cu" for SMD, "*.Cu" for through-hole
    polygon: Optional[list[tuple[float, float]]]  = None

    @model_validator(mode="after")
    def _check(self) -> "Pad":
        if self.type in ("thru_hole", "npth") and self.drill <= 0:
            raise ValueError(f"pad {self.number}: through-hole pad needs drill > 0")
        if self.shape == "polygon" and (not self.polygon or len(self.polygon) < 3):
            raise ValueError(f"pad {self.number}: polygon pad needs >= 3 points")
        return self


class Footprint(BaseModel):
    """Footprint definition. `silkscreen` = line segments (x1,y1,x2,y2); `courtyard` = (x1,y1,x2,y2)."""

    name: str
    category: str = "Custom components"
    description: str = ""
    ref_prefix: str = "U"
    pads: list[Pad]
    silkscreen: list[tuple[float, float, float, float]] = Field(default_factory=list)
    courtyard: Optional[tuple[float, float, float, float]]  = None
    source: str = "user-defined"
    verified: bool = False

    def model_post_init(self, _ctx) -> None:
        if self.courtyard is None and self.pads:
            m = 0.25
            self.courtyard = (
                min(p.x - p.width / 2 for p in self.pads) - m,
                min(p.y - p.height / 2 for p in self.pads) - m,
                max(p.x + p.width / 2 for p in self.pads) + m,
                max(p.y + p.height / 2 for p in self.pads) + m,
            )


class Component(BaseModel):
    ref: str
    value: str = ""
    footprint: str
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    layer: CopperLayer = "F.Cu"
    properties: dict[str, str] = Field(default_factory=dict)
    pad_nets: dict[str, str] = Field(default_factory=dict)

    @property
    def mirrored(self) -> bool:
        return self.layer == "B.Cu"


class BoardLayer(BaseModel):
    name: str
    kind: Literal["copper", "silkscreen", "mechanical"]


class Track(BaseModel):
    net: Optional[str] = None
    layer: CopperLayer
    width: float = Field(gt=0)
    x1: float
    y1: float
    x2: float
    y2: float


class Via(BaseModel):
    net: Optional[str] = None
    x: float
    y: float
    drill: float = Field(gt=0)
    diameter: float = Field(gt=0)

    @model_validator(mode="after")
    def _check(self) -> "Via":
        if self.drill >= self.diameter:
            raise ValueError("via drill must be smaller than its diameter")
        return self


def _default_layers() -> list[BoardLayer]:
    return [
        BoardLayer(name="F.Cu", kind="copper"),
        BoardLayer(name="B.Cu", kind="copper"),
        BoardLayer(name="F.SilkS", kind="silkscreen"),
        BoardLayer(name="B.SilkS", kind="silkscreen"),
        BoardLayer(name="Edge.Cuts", kind="mechanical"),
    ]


class Board(BaseModel):
    width: float = Field(default=100.0, gt=0)
    height: float = Field(default=80.0, gt=0)
    thickness: float = Field(default=1.6, gt=0)
    origin: tuple[float, float] = (0.0, 0.0)
    grid: float = Field(default=1.0, gt=0)
    layers: list[BoardLayer] = Field(default_factory=_default_layers)


class Project(BaseModel):
    """A PCB project. `footprints` holds project-local copies so a project is self-contained."""

    name: str
    board: Board = Field(default_factory=Board)
    components: list[Component] = Field(default_factory=list)
    footprints: dict[str, Footprint] = Field(default_factory=dict)
    rules: dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_RULES))
    nets: list[str] = Field(default_factory=list)
    tracks: list[Track] = Field(default_factory=list)
    vias: list[Via] = Field(default_factory=list)

    def get(self, ref: str) -> Component:
        for c in self.components:
            if c.ref == ref:
                return c
        raise KeyError(ref)

    def next_ref(self, prefix: str) -> str:
        n = 0
        for c in self.components:
            m = re.fullmatch(rf"{re.escape(prefix)}(\d+)", c.ref)
            if m:
                n = max(n, int(m.group(1)))
        return f"{prefix}{n + 1}"

    def add_component(self, fp: Footprint, x: float, y: float, layer: CopperLayer = "F.Cu") -> Component:
        self.footprints.setdefault(fp.name, fp.model_copy(deep=True))
        comp = Component(ref=self.next_ref(fp.ref_prefix), footprint=fp.name, x=x, y=y, layer=layer)
        self.components.append(comp)
        return comp

    def rename(self, ref: str, new_ref: str) -> None:
        new_ref = new_ref.strip()
        if not new_ref:
            raise ValueError("reference cannot be empty")
        if new_ref != ref and any(c.ref == new_ref for c in self.components):
            raise ValueError(f"reference {new_ref} already exists")
        self.get(ref).ref = new_ref

    def remove(self, ref: str) -> None:
        component = self.get(ref)
        old_nets = set(component.pad_nets.values())
        self.components = [c for c in self.components if c.ref != ref]
        for net in old_nets:
            self._prune_net(net)

    def _prune_net(self, name: str) -> None:
        if any(name in component.pad_nets.values() for component in self.components):
            return
        if any(track.net == name for track in self.tracks) or any(via.net == name for via in self.vias):
            return
        self.nets = [net for net in self.nets if net != name]

    def ensure_net(self, name: str) -> None:
        name = name.strip()
        if not name:
            raise ValueError("net name cannot be empty")
        if name not in self.nets:
            self.nets.append(name)

    def assign_pad(self, ref: str, pad_number: str, net: str | None) -> None:
        component = self.get(ref)
        if not any(pad.number == pad_number for pad in self.footprints[component.footprint].pads):
            raise KeyError(f"pad {ref}-{pad_number} does not exist")
        old_net = component.pad_nets.get(pad_number)
        if net is None or not net.strip():
            component.pad_nets.pop(pad_number, None)
            if old_net:
                self._prune_net(old_net)
            return
        name = net.strip()
        self.ensure_net(name)
        component.pad_nets[pad_number] = name
        if old_net and old_net != name:
            self._prune_net(old_net)

    def rule(self, name: str) -> float:
        try:
            return self.rules[name]
        except KeyError:
            try:
                return DEFAULT_RULES[name]
            except KeyError:
                raise KeyError(f"unknown design rule {name!r}") from None
