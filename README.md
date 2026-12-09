# PyPCB Studio — Milestone 1 (application foundation)

Local, offline, free PCB design tool. Python 3.12 · PySide6 · Shapely · Pydantic · SQLite.

## Run on Windows
Open Command Prompt or PowerShell in the project folder. On first run, create the virtual environment and install the
dependencies:
```bat
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```
Start the app from the project folder with:
```bat
.venv\Scripts\python.exe main.py
```
After setup, you can also start it by double-clicking `run_app.bat` in File Explorer.
Data lives in `%USERPROFILE%\PyPCB Studio\` (`pypcb_studio.db`, `logs\`). Override with env var `PYPCB_HOME`.

## Tests
```bat
python -m pytest -q
```

## Build the .exe (on Windows)
Double-click `build_exe.bat` → `dist\PyPCBStudio\PyPCBStudio.exe` (PyInstaller, one-folder build).

## Using it
Double-click a footprint in the Component Explorer to arm it, click the board to place (Esc / right-click stops).
Drag to move (snaps to grid) · `R` rotate 90° · `F` flip F.Cu/B.Cu · `Del` delete · Ctrl+Z/Y undo/redo ·
mouse wheel zoom · middle-drag pan · Ctrl+S save to SQLite · File → Export/Import JSON, Backup/Restore DB.
Select a component and double-click a pad's Net cell to assign a net. The Connectivity and Unconnected Nets tabs
show copper groups and airwires. Route → Auto-route a net (45°) draws direct front-layer connections and rejects
routes that would create a copper short.
For interactive wiring, press `X`, click a starting pad, click any route corners, then click the destination pad.
Press `V` to add a via and switch copper layers; `Esc` cancels. The library includes through-hole axial resistors,
3/5 mm LEDs, a labeled battery input, individually placeable Arduino Uno R3 shield-header footprints, and a
32-pad Arduino pinout reference layout. Use **Edit → Board size...** to resize the current board. Double-click
a pad's **Label** cell in the Properties Inspector to set or change `+` / `-` polarity text.
Use **Run DRC** to check board-edge clearance, minimum track width/drill, copper clearance/shorts, and unrouted
connections. Results cover only these implemented checks and are not manufacturing certification. Use **File →
Export KiCad PCB...** or the toolbar button to write a `.kicad_pcb` board for KiCad 9.0. Open and verify the exported
design and all unverified footprints in KiCad before fabrication; schematic, 3D model, and manufacturing-file exports
are not included.

## Layout
```
main.py                 entry point
pypcb/models.py         Pydantic models (Board, Footprint, Pad, Component, Project)
pypcb/geometry.py       Shapely pad geometry, rotation/mirror transforms
pypcb/connectivity.py   Copper groups, shorts, net status, and airwires
pypcb/routing.py        45-degree route drafts and short-checked route commits
pypcb/footprints.py     built-in generic footprint library
pypcb/db.py             SQLite schema v2, migrations, save/load, backup, search
pypcb/history.py        undo/redo
pypcb/ui/               PySide6 canvas + main window (UI contains no engineering logic)
tests/                  pytest suite
```

## Status
| Milestone 1 item | State |
|---|---|
| SQLite schema, migrations, FK, indexes, transactions, integrity check, backup/restore, search | done, tested |
| Project save/reopen preserving components + footprint geometry | done, tested (exact round-trip) |
| Dark workspace, menus, toolbar, explorer, canvas, inspector, bottom panel | done |
| Grid, snap, place/move/rotate/flip/delete, multi-select, undo/redo, zoom/pan | done |
| Pad nets, copper connectivity/airwires, interactive and basic 45° routing | done |
| Footprint preview in explorer, footprint editor, pad editing | not yet (Milestone 2) |
| Clearance-aware routing, complete manufacturing-grade DRC, schematic editor, electrical simulation, Gerber/Excellon/BOM/pick-and-place | not yet |
| Basic DRC checks and KiCad 9.0 PCB export | implemented; verify output in KiCad before fabrication |
| USB connector and mechanically accurate Arduino Uno R3 shield footprint | not yet; the 32-pad pinout is reference-only |

## Verification caveat
All built-in footprints are **generic and marked `verified=False`** (IPC-7351-style approximations / standard 2.54 mm
pitch). Arduino shield-header locations are individual generic headers, not a verified full-board outline. Do not
send a board to fabrication using these without checking each against the part datasheet.
The UI shows `[unverified]` next to them. The current 45° router does not perform clearance-aware obstacle
avoidance, and the app has no schematic or electrical component models for circuit simulation. Connectivity is not
circuit simulation. Nothing in the app claims manufacturing readiness.
