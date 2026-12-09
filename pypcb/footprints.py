"""Built-in footprint library.

IMPORTANT: every footprint here is GENERIC and verified=False. Land patterns are IPC-7351-style approximations
or standard pitch geometry - confirm against the part datasheet / fabricator before manufacturing.
Not yet included (needs datasheet-verified geometry): USB connector and the Uno's complete shield outline.
"""
from __future__ import annotations

import math

from .models import Footprint, Pad

CATEGORIES = [
    "Resistors", "Capacitors", "Inductors", "Diodes", "Transistors", "ICs", "Connectors",
    "Arduino headers", "Raspberry Pi headers", "Sensors", "Custom components",
]
_GEN = "Generic approximation (IPC-7351 style / standard pitch) - UNVERIFIED, check datasheet"
PENDING = ["USB connector", "dimensionally accurate Arduino Uno R3 shield outline"]


def _rect_lines(x1, y1, x2, y2):
    return [(x1, y1, x2, y1), (x2, y1, x2, y2), (x2, y2, x1, y2), (x1, y2, x1, y1)]


def _chip(name, cat, prefix, desc, pw, ph, off) -> Footprint:
    gap, y = off - pw / 2 - 0.2, ph / 2 + 0.1
    return Footprint(
        name=name, category=cat, description=desc, ref_prefix=prefix, source=_GEN,
        pads=[Pad(number="1", x=-off, width=pw, height=ph), Pad(number="2", x=off, width=pw, height=ph)],
        silkscreen=[(-gap, -y, gap, -y), (-gap, y, gap, y)],
    )


def _thru(num, shape, x, y, w, drill, label="") -> Pad:
    return Pad(number=str(num), label=label, shape=shape, x=x, y=y, width=w, height=w,
               drill=drill, type="thru_hole", layer="*.Cu")


def _axial_resistor(name: str, pitch: float) -> Footprint:
    body_half = pitch / 2 - 1.2
    return Footprint(
        name=name, category="Resistors", ref_prefix="R", source=_GEN,
        description=f"Generic axial through-hole resistor, {pitch:g} mm lead pitch",
        pads=[_thru(1, "circle", -pitch / 2, 0, 2.0, 0.8),
              _thru(2, "circle", pitch / 2, 0, 2.0, 0.8)],
        silkscreen=_rect_lines(-body_half, -1.5, body_half, 1.5),
    )


def _led_through_hole(diameter: float) -> Footprint:
    radius = diameter / 2
    circle = [
        (radius * math.cos(i * math.tau / 24),
         radius * math.sin(i * math.tau / 24),
         radius * math.cos((i + 1) * math.tau / 24),
         radius * math.sin((i + 1) * math.tau / 24))
        for i in range(24)
    ]
    return Footprint(
        name=f"LED_THT_{diameter:g}mm_P2.54mm", category="Diodes", ref_prefix="D", source=_GEN,
        description=f"Generic {diameter:g} mm through-hole LED; pad 1 anode (+), pad 2 cathode (-)",
        pads=[_thru(1, "circle", -1.27, 0, 1.8, 0.8, "A (+)"),
              _thru(2, "circle", 1.27, 0, 1.8, 0.8, "K (-)")],
        silkscreen=circle,
    )


def dip(n: int, row: float = 7.62, pitch: float = 2.54) -> Footprint:
    half = n // 2
    y0 = -(half - 1) * pitch / 2
    pads = [_thru(i + 1, "rect" if i == 0 else "oval", -row / 2, y0 + i * pitch, 1.6, 0.8) for i in range(half)]
    pads += [_thru(half + i + 1, "oval", row / 2, -y0 - i * pitch, 1.6, 0.8) for i in range(half)]
    h = half * pitch / 2
    return Footprint(name=f"DIP-{n}", category="ICs", ref_prefix="U", source=_GEN,
                     description=f"DIP-{n}, {pitch} mm pitch, {row} mm row spacing, origin = body centre",
                     pads=pads, silkscreen=_rect_lines(-2.0, -h, 2.0, h))


def header(name: str, cols: int, rows: int, cat="Connectors", desc="", pitch: float = 2.54,
           labels: tuple[str, ...] = ()) -> Footprint:
    """`rows` x `cols` header, origin at pin 1. 1-column: pins run down; 2-column: odd pins left, even right."""
    pads = []
    for r in range(rows):
        for c in range(cols):
            n = r * cols + c + 1
            label = labels[n - 1] if len(labels) >= n else ""
            pads.append(_thru(n, "rect" if n == 1 else "oval", c * pitch, r * pitch, 1.7, 1.0, label))
    m = 1.33
    return Footprint(name=name, category=cat, ref_prefix="J", source=_GEN, description=desc or name, pads=pads,
                     silkscreen=_rect_lines(-m, -m, (cols - 1) * pitch + m, (rows - 1) * pitch + m))


def arduino_uno_full_pinout() -> Footprint:
    """Logical 32-pin reference block; not a mechanically aligned Uno shield footprint."""
    banks = (
        ("D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7"),
        ("D8", "D9", "D10", "D11", "D12", "D13", "GND", "AREF", "SDA", "SCL"),
        ("IOREF", "RESET", "3V3", "5V", "GND", "GND", "VIN", "NC"),
        ("A0", "A1", "A2", "A3", "A4", "A5"),
    )
    pads: list[Pad] = []
    silk = []
    pitch = 2.54
    for row, labels in enumerate(banks):
        y = row * 7.62
        x_start = -(len(labels) - 1) * pitch / 2
        for column, label in enumerate(labels):
            number = len(pads) + 1
            pads.append(_thru(number, "rect" if number == 1 else "oval",
                              x_start + column * pitch, y, 1.7, 1.0, label))
        left, right = x_start - 1.5, x_start + (len(labels) - 1) * pitch + 1.5
        silk.extend(_rect_lines(left, y - 1.5, right, y + 1.5))
    return Footprint(
        name="Arduino_Uno_R3_Full_Pinout_Reference",
        category="Arduino headers",
        ref_prefix="J",
        source=_GEN,
        description=(
            "32 labeled Uno R3 shield pins in four logical banks; reference-only layout, "
            "not mechanically aligned to the Arduino board."
        ),
        pads=pads,
        silkscreen=silk,
    )


def all_footprints() -> dict[str, Footprint]:
    fps = [
        _chip("R_0603", "Resistors", "R", "0603 resistor", 0.8, 0.95, 0.825),
        _chip("R_0805", "Resistors", "R", "0805 resistor", 1.025, 1.4, 0.9125),
        _chip("C_0603", "Capacitors", "C", "0603 capacitor", 0.8, 0.95, 0.825),
        _chip("C_0805", "Capacitors", "C", "0805 capacitor", 1.025, 1.4, 0.9125),
        _axial_resistor("R_Axial_P7.62mm", 7.62),
        _axial_resistor("R_Axial_P10.16mm", 10.16),
        _led_through_hole(3.0),
        _led_through_hole(5.0),
        dip(8), dip(16),
        Footprint(
            name="TO-220-3_Vertical", category="Transistors", ref_prefix="Q", source=_GEN,
            description="TO-220-3 vertical, 2.54 mm pitch",
            pads=[_thru(1, "rect", -2.54, 0, 1.8, 1.1), _thru(2, "oval", 0, 0, 1.8, 1.1), _thru(3, "oval", 2.54, 0, 1.8, 1.1)],
            silkscreen=_rect_lines(-5.1, -3.8, 5.1, 1.6)),
        header("Header_1x04_P2.54mm", 1, 4, desc="2.54 mm male header 1x4"),
        header("Header_1x08_P2.54mm", 1, 8, desc="2.54 mm male header 1x8"),
        header("Socket_1x08_P2.54mm", 1, 8, desc="2.54 mm female header 1x8 (same land pattern as male)"),
        header("Socket_1x10_P2.54mm", 1, 10, desc="2.54 mm female header 1x10"),
        header("RPi_GPIO_2x20_P2.54mm", 2, 20, cat="Raspberry Pi headers", desc="Raspberry Pi 40-pin GPIO, 2.54 mm"),
        header("Generic_Sensor_Conn_1x04", 1, 4, cat="Sensors", desc="Generic 4-pin sensor connector (VCC/GND/SIG/SIG)"),
        header("Battery_2P_5.08mm", 1, 2, cat="Connectors",
               desc="Generic 2-pin battery input; pad 1 positive, pad 2 negative",
               pitch=5.08, labels=("+", "-")),
        header("Arduino_Uno_R3_Digital_1x8", 1, 8, cat="Arduino headers",
               desc="Generic shield header for Arduino Uno R3 pins D0-D7; unverified geometry",
               labels=("D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7")),
        header("Arduino_Uno_R3_Digital_1x10", 1, 10, cat="Arduino headers",
               desc="Generic shield header for Arduino Uno R3 pins D8-D13, GND, AREF, SDA, SCL; unverified geometry",
               labels=("D8", "D9", "D10", "D11", "D12", "D13", "GND", "AREF", "SDA", "SCL")),
        header("Arduino_Uno_R3_Power_1x8", 1, 8, cat="Arduino headers",
               desc="Generic shield header for Arduino Uno R3 power pins; unverified geometry",
               labels=("IOREF", "RESET", "3V3", "5V", "GND", "GND", "VIN", "NC")),
        header("Arduino_Uno_R3_Analog_1x6", 1, 6, cat="Arduino headers",
               desc="Generic shield header for Arduino Uno R3 analog pins A0-A5; unverified geometry",
               labels=("A0", "A1", "A2", "A3", "A4", "A5")),
        arduino_uno_full_pinout(),
        Footprint(
            name="ScrewTerminal_2P_5.08mm", category="Connectors", ref_prefix="J", source=_GEN,
            description="2-pole screw terminal, 5.08 mm pitch",
            pads=[_thru(1, "rect", 0, 0, 2.4, 1.3), _thru(2, "circle", 5.08, 0, 2.4, 1.3)],
            silkscreen=_rect_lines(-2.54, -3.75, 7.62, 3.75)),
    ]
    return {f.name: f for f in fps}
