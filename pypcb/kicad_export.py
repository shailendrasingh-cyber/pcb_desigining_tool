"""Export a PyPCB project as a KiCad PCB s-expression board file."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from .models import Component, Pad, Project


def _q(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _n(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def _uid() -> str:
    return str(uuid.uuid4())


def _point(x: float, y: float) -> str:
    return f"(xy {_n(x)} {_n(y)})"


def _pad_layers(component: Component, pad: Pad) -> tuple[str, ...]:
    if pad.type == "npth":
        return ("*.Cu", "*.Mask")
    if pad.type == "thru_hole" or pad.layer == "*.Cu":
        return ("*.Cu", "*.Mask")
    side = component.layer[0]
    return (f"{side}.Cu", f"{side}.Paste", f"{side}.Mask")


def _pad_shape(pad: Pad) -> str:
    return "custom" if pad.shape == "polygon" else pad.shape


def _pad_sexp(component: Component, pad: Pad, net_ids: dict[str, int]) -> list[str]:
    lines = [
        f"(pad {_q(pad.number)} "
        f"{'np_thru_hole' if pad.type == 'npth' else pad.type} {_pad_shape(pad)}",
        f"  (at {_n(pad.x)} {_n(pad.y)})",
        f"  (size {_n(pad.width)} {_n(pad.height)})",
    ]
    if pad.drill > 0:
        lines.append(f"  (drill {_n(pad.drill)})")
    layers = " ".join(_q(layer) for layer in _pad_layers(component, pad))
    lines.append(f"  (layers {layers})")
    net = component.pad_nets.get(pad.number)
    if net and pad.type != "npth":
        lines.append(f"  (net {net_ids[net]} {_q(net)})")
    if pad.shape == "polygon":
        points = " ".join(_point(x, y) for x, y in (pad.polygon or []))
        lines.extend([
            "  (options (clearance outline) (anchor rect))",
            f"  (primitives (gr_poly (pts {points}) (width 0.05) (fill yes)))",
        ])
    lines.append(f"  (uuid {_q(_uid())}))")
    return lines


def _footprint_sexp(project: Project, component: Component, net_ids: dict[str, int]) -> list[str]:
    footprint = project.footprints[component.footprint]
    silk = "B.SilkS" if component.layer == "B.Cu" else "F.SilkS"
    courtyard = "B.CrtYd" if component.layer == "B.Cu" else "F.CrtYd"
    reference_y = component.y - 2.5
    value_y = component.y - 1.4
    lines = [
        f"  (footprint {_q('PyPCB_Generated:' + footprint.name)}",
        f"    (layer {_q(component.layer)})",
        f"    (at {_n(component.x)} {_n(component.y)} {_n(component.rotation)})",
        f"    (uuid {_q(_uid())})",
        f"    (property \"Reference\" {_q(component.ref)}",
        f"      (at {_n(component.x)} {_n(reference_y)} 0) (layer {_q(silk)})",
        "      (effects (font (size 1 1) (thickness 0.15)))",
        f"      (uuid {_q(_uid())}))",
        f"    (property \"Value\" {_q(component.value or footprint.name)}",
        f"      (at {_n(component.x)} {_n(value_y)} 0) (layer {_q(silk)})",
        "      (effects (font (size 1 1) (thickness 0.15)))",
        f"      (uuid {_q(_uid())}))",
    ]
    for x1, y1, x2, y2 in footprint.silkscreen:
        lines.extend([
            f"    (fp_line (start {_n(x1)} {_n(y1)}) (end {_n(x2)} {_n(y2)})",
            f"      (stroke (width 0.12) (type default)) (layer {_q(silk)})",
            f"      (uuid {_q(_uid())}))",
        ])
    if footprint.courtyard:
        x1, y1, x2, y2 = footprint.courtyard
        lines.extend([
            f"    (fp_rect (start {_n(x1)} {_n(y1)}) (end {_n(x2)} {_n(y2)})",
            f"      (stroke (width 0.05) (type default)) (fill none) (layer {_q(courtyard)})",
            f"      (uuid {_q(_uid())}))",
        ])
    for pad in footprint.pads:
        lines.extend("    " + line for line in _pad_sexp(component, pad, net_ids))
        if pad.label:
            label_y = pad.y - max(0.8, pad.height / 2 + 0.25)
            lines.extend([
                f"    (fp_text user {_q(pad.label)} (at {_n(pad.x)} {_n(label_y)} 0)",
                f"      (layer {_q(silk)}) (effects (font (size 0.7 0.7) (thickness 0.1)))",
                f"      (uuid {_q(_uid())}))",
            ])
    lines.append("  )")
    return lines


def export_kicad_pcb(project: Project, path: str | Path) -> list[str]:
    """Write a KiCad 9-compatible board file and return warnings about unverified footprints."""
    for component in project.components:
        if component.footprint not in project.footprints:
            raise ValueError(f"{component.ref} references missing footprint {component.footprint!r}")
        pad_numbers = {pad.number for pad in project.footprints[component.footprint].pads}
        unknown = set(component.pad_nets) - pad_numbers
        if unknown:
            raise ValueError(f"{component.ref} assigns nets to unknown pads: {', '.join(sorted(unknown))}")

    net_names = list(project.nets)
    for component in project.components:
        net_names.extend(component.pad_nets.values())
    net_names.extend(track.net for track in project.tracks if track.net)
    net_names.extend(via.net for via in project.vias if via.net)
    net_ids = {name: index for index, name in enumerate(dict.fromkeys(net_names), start=1)}
    lines = [
        "(kicad_pcb",
        "  (version 20241229)",
        '  (generator "pcbnew")',
        '  (generator_version "9.0")',
        f"  (general (thickness {_n(project.board.thickness)}) (legacy_teardrops no))",
        '  (paper "A4")',
        "  (layers",
        '    (0 "F.Cu" signal)',
        '    (2 "B.Cu" signal)',
        '    (9 "F.Adhes" user "F.Adhesive")',
        '    (11 "B.Adhes" user "B.Adhesive")',
        '    (13 "F.Paste" user)',
        '    (15 "B.Paste" user)',
        '    (5 "F.SilkS" user "F.Silkscreen")',
        '    (7 "B.SilkS" user "B.Silkscreen")',
        '    (1 "F.Mask" user)',
        '    (3 "B.Mask" user)',
        '    (25 "Edge.Cuts" user)',
        '    (27 "Margin" user)',
        '    (31 "F.CrtYd" user "F.Courtyard")',
        '    (29 "B.CrtYd" user "B.Courtyard")',
        '    (35 "F.Fab" user)',
        '    (33 "B.Fab" user)',
        '    (39 "User.1" user)',
        "  )",
        "  (setup (pad_to_mask_clearance 0))",
        '  (net 0 "")',
    ]
    for name, net_id in net_ids.items():
        lines.append(f"  (net {net_id} {_q(name)})")

    for component in project.components:
        lines.extend(_footprint_sexp(project, component, net_ids))
    for track in project.tracks:
        net = track.net or ""
        lines.extend([
            f"  (segment (start {_n(track.x1)} {_n(track.y1)}) (end {_n(track.x2)} {_n(track.y2)})",
            f"    (width {_n(track.width)}) (layer {_q(track.layer)})",
            f"    (net {net_ids.get(net, 0)}) (uuid {_q(_uid())}))",
        ])
    for via in project.vias:
        net = via.net or ""
        lines.extend([
            f"  (via (at {_n(via.x)} {_n(via.y)}) (size {_n(via.diameter)}) (drill {_n(via.drill)})",
            f"    (layers \"F.Cu\" \"B.Cu\") (net {net_ids.get(net, 0)}) (uuid {_q(_uid())}))",
        ])

    x0, y0 = project.board.origin
    x1, y1 = x0 + project.board.width, y0 + project.board.height
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    for start, end in zip(corners, corners[1:] + corners[:1]):
        lines.extend([
            f"  (gr_line (start {_n(start[0])} {_n(start[1])}) (end {_n(end[0])} {_n(end[1])})",
            '    (stroke (width 0.05) (type default)) (layer "Edge.Cuts")',
            f"    (uuid {_q(_uid())}))",
        ])
    lines.append(")")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return [
        f"{component.footprint} is marked unverified."
        for component in project.components
        if not project.footprints[component.footprint].verified
    ]
