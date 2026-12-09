"""Main application window (dark engineering workspace)."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QPalette
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QPlainTextEdit, QTableWidget, QTableWidgetItem, QTabWidget, QToolBar, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from pypcb import __version__, connectivity, db, routing
from pypcb.footprints import CATEGORIES, PENDING, all_footprints
from pypcb.history import UndoStack
from pypcb.models import Board, Project
from canvas import PCBCanvas

log = logging.getLogger("pypcb.ui")
GRIDS = [0.1, 0.25, 0.5, 1.0, 1.27, 2.54]


class _ConsoleHandler(logging.Handler):
    def __init__(self, widget: QPlainTextEdit) -> None:
        super().__init__()
        self.widget = widget

    def emit(self, record: logging.LogRecord) -> None:
        self.widget.appendPlainText(self.format(record))


class NewProjectDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New project")
        form = QFormLayout(self)
        self.name = QLineEdit("Untitled")
        self.w, self.h = QDoubleSpinBox(), QDoubleSpinBox()
        for sp, v in ((self.w, 160.0), (self.h, 110.0)):
            sp.setRange(5, 1000)
            sp.setDecimals(2)
            sp.setSuffix(" mm")
            sp.setValue(v)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow("Name", self.name)
        form.addRow("Board width", self.w)
        form.addRow("Board height", self.h)
        form.addRow(bb)


def _spin(lo=-10000.0, hi=10000.0, step=0.1) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(3)
    s.setSingleStep(step)
    return s


class MainWindow(QMainWindow):
    def __init__(self, db_path: str | Path | None = None) -> None:
        super().__init__()
        self.db_path = Path(db_path) if db_path else db.default_db_path()
        self.conn = db.connect(self.db_path)
        db.migrate(self.conn)
        self.library = all_footprints()
        db.index_library(self.conn, self.library)
        self.project: Project | None = None
        self.undo_stack = UndoStack()
        self.dirty, self._db_known, self._loading, self._cur = False, False, False, None

        self.canvas = PCBCanvas()
        self.setCentralWidget(self.canvas)
        self._build_docks()
        self._build_actions()
        self.canvas.selection_changed.connect(self._on_selection)
        self.canvas.moved.connect(self._on_moved)
        self.canvas.route_committed.connect(self._on_route_committed)
        self.canvas.route_layer_changed.connect(self.route_layer_combo.setCurrentText)
        self.canvas.message.connect(lambda m: log.warning(m))
        self.canvas.place_requested.connect(lambda x, y: self.place_component(self.canvas.armed, x, y))
        self.canvas.cursor_moved.connect(lambda x, y: self.statusBar().showMessage(f"X {x:.3f}  Y {y:.3f} mm"))

        self._handler = _ConsoleHandler(self.console)
        self._handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"))
        logging.getLogger("pypcb").addHandler(self._handler)
        logging.getLogger("pypcb").setLevel(logging.INFO)
        log.info("PyPCB Studio %s - database: %s (schema v%d)", __version__, self.db_path, db.SCHEMA_VERSION)
        log.info("Library: %d generic footprints (all UNVERIFIED). Pending verified geometry: %s",
                 len(self.library), ", ".join(PENDING))
        self.resize(1500, 900)
        self._set_project(Project(name="Untitled", board=Board(width=160, height=110)), known=False)

    # ------------------------------------------------------------- UI build
    def _build_docks(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search footprints...")
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        lay.addWidget(self.search)
        lay.addWidget(self.tree)
        lay.addWidget(QLabel("Double-click to arm, click board to place.\nEsc / right-click: stop placing."))
        self.search.textChanged.connect(self._fill_tree)
        self.tree.itemDoubleClicked.connect(self._tree_activated)
        self._dock("Component Explorer", w, Qt.LeftDockWidgetArea)
        self._fill_tree("")

        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        self.p_ref, self.p_val, self.p_fp = QLineEdit(), QLineEdit(), QLabel("-")
        self.p_x, self.p_y, self.p_rot = _spin(), _spin(), _spin(-360, 360, 90)
        self.p_layer = QComboBox()
        self.p_layer.addItems(["F.Cu", "B.Cu"])
        for lbl, wd in (("Reference", self.p_ref), ("Value", self.p_val), ("Footprint", self.p_fp), ("X (mm)", self.p_x),
                        ("Y (mm)", self.p_y), ("Rotation (deg)", self.p_rot), ("Layer", self.p_layer)):
            form.addRow(lbl, wd)
        self.pad_table = QTableWidget(0, 8)
        self.pad_table.setHorizontalHeaderLabels(["Pad", "Shape", "W", "H", "Drill", "Type", "Layer", "Net"])
        self.pad_table.setEditTriggers(QTableWidget.DoubleClicked)
        self.pad_table.itemChanged.connect(self._pad_item_changed)
        lay.addLayout(form)
        lay.addWidget(QLabel("Pads - double-click a Net cell to assign a net (blank = none).\nPad geometry is read-only until the footprint editor (M2)."))
        lay.addWidget(self.pad_table)
        for wd in (self.p_ref, self.p_val, self.p_x, self.p_y, self.p_rot):
            wd.editingFinished.connect(self._apply_props)
        self.p_layer.activated.connect(lambda _: self._apply_props())
        self.props_panel = w
        self._dock("Properties Inspector", w, Qt.RightDockWidgetArea)
        w.setEnabled(False)

        tabs = QTabWidget()
        self.console = QPlainTextEdit()
        self.info = QPlainTextEdit()
        tabs.addTab(self.console, "Console")
        tabs.addTab(self.info, "Project Info")
        self.drc_view = QPlainTextEdit("DRC engine not implemented yet (Milestone 5). No checks have been run.")
        self.conn_view, self.unconn_view, self.mfg_view = QPlainTextEdit(), QPlainTextEdit(), QPlainTextEdit()
        for t, title in ((self.drc_view, "DRC Results"), (self.conn_view, "Connectivity"),
                         (self.unconn_view, "Unconnected Nets"), (self.mfg_view, "Manufacturing Warnings")):
            tabs.addTab(t, title)
        for t in (self.console, self.info, self.drc_view, self.conn_view, self.unconn_view, self.mfg_view):
            t.setReadOnly(True)
        self._dock("Output", tabs, Qt.BottomDockWidgetArea)

    def _dock(self, title: str, widget: QWidget, area) -> None:
        d = QDockWidget(title, self)
        d.setWidget(widget)
        self.addDockWidget(area, d)

    def _act(self, text, slot, shortcut=None, enabled=True, tip="", checkable=False) -> QAction:
        a = QAction(text, self)
        a.setEnabled(enabled)
        a.setCheckable(checkable)
        if shortcut:
            a.setShortcut(shortcut)
        if tip:
            a.setToolTip(tip)
        if slot:
            a.triggered.connect(lambda _=False, s=slot: s())
        return a

    def _build_actions(self) -> None:
        A = self._act
        self.a_new, self.a_open, self.a_save = A("New", self.new_project, "Ctrl+N"), A("Open...", self.open_dialog, "Ctrl+O"), A("Save", self.save_project, "Ctrl+S")
        self.a_undo, self.a_redo = A("Undo", self.undo, "Ctrl+Z"), A("Redo", self.redo, "Ctrl+Y")
        self.a_rot, self.a_flip, self.a_del = A("Rotate 90", self.rotate_selected, "R"), A("Flip layer", self.flip_selected, "F"), A("Delete", self.delete_selected, "Del")
        self.a_fit = A("Zoom to board", self.canvas.fit_board, "Ctrl+0")
        self.a_snap = A("Snap to grid", self._toggle_snap, checkable=True)
        self.a_snap.setChecked(True)
        mb = self.menuBar()
        m = mb.addMenu("&File")
        for a in (self.a_new, self.a_open, self.a_save):
            m.addAction(a)
        m.addSeparator()
        for a in (A("Export project JSON...", self.export_json), A("Import project JSON...", self.import_json),
                  A("Backup database...", self.backup_db), A("Restore database...", self.restore_db)):
            m.addAction(a)
        m.addSeparator()
        m.addAction(A("Exit", self.close))
        m = mb.addMenu("&Edit")
        for a in (self.a_undo, self.a_redo, self.a_rot, self.a_flip, self.a_del):
            m.addAction(a)
        m = mb.addMenu("&View")
        m.addAction(self.a_fit)
        m.addAction(self.a_snap)
        mb.addMenu("&Place").addAction(A("Arm selected explorer footprint", self._arm_selected))
        self.a_route = A("Route tracks", None, "X", checkable=True, tip="Route tool (X)")
        self.a_route.toggled.connect(self._toggle_route)
        self.a_via = A("Add via / switch layer", self.canvas.route_via, "V", tip="While routing: via at last point, switch layer (V)")
        self.a_45 = A("45\u00b0 routing", None, checkable=True)
        self.a_45.setChecked(True)
        self.a_45.toggled.connect(lambda on: setattr(self.canvas, "route45", on))
        m = mb.addMenu("&Route")
        for a in (self.a_route, self.a_via, self.a_45):
            m.addAction(a)
        for title, ms in (("Inspect", "M5"), ("Tools", "M2+"), ("Manufacturing", "M6"), ("Settings", "-")):
            mb.addMenu(title).addAction(A(f"Planned ({ms})", None, enabled=False))
        mb.addMenu("&Help").addAction(A("About", lambda: QMessageBox.about(self, "PyPCB Studio", f"PyPCB Studio {__version__}\nMilestone 1 - application foundation")))

        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)
        for a in (self.a_new, self.a_open, self.a_save, self.a_undo, self.a_redo, self.a_fit):
            tb.addAction(a)
        tb.addSeparator()
        tb.addWidget(QLabel(" Grid "))
        self.grid_combo = QComboBox()
        for g in GRIDS:
            self.grid_combo.addItem(f"{g} mm", g)
        self.grid_combo.setCurrentIndex(GRIDS.index(1.0))
        self.grid_combo.activated.connect(lambda i: self._set_grid(GRIDS[i]))
        tb.addWidget(self.grid_combo)
        tb.addWidget(QLabel("  Place on "))
        self.layer_combo = QComboBox()
        self.layer_combo.addItems(["F.Cu", "B.Cu"])
        tb.addWidget(self.layer_combo)
        tb.addSeparator()
        tb.addAction(self.a_route)
        tb.addAction(self.a_45)
        tb.addWidget(QLabel(" Layer "))
        self.route_layer_combo = QComboBox()
        self.route_layer_combo.addItems(["F.Cu", "B.Cu"])
        self.route_layer_combo.activated.connect(self._route_layer_activated)
        tb.addWidget(self.route_layer_combo)
        tb.addWidget(QLabel(" Width "))
        self.width_spin = QDoubleSpinBox()
        self.width_spin.setRange(0.05, 10.0)
        self.width_spin.setDecimals(2)
        self.width_spin.setSingleStep(0.05)
        self.width_spin.setSuffix(" mm")
        self.width_spin.setValue(0.25)
        self.width_spin.valueChanged.connect(lambda v: setattr(self.canvas, "track_width", v))
        tb.addWidget(self.width_spin)
        tb.addSeparator()
        tb.addAction(A("Run DRC", None, enabled=False, tip="Milestone 5"))
        tb.addAction(A("Export Gerber", None, enabled=False, tip="Milestone 6"))

    # ------------------------------------------------------------ explorer
    def _fill_tree(self, text: str) -> None:
        self.tree.clear()
        found = db.search_footprints(self.conn, text.strip())
        cats = {}
        for cat in CATEGORIES:
            cats[cat] = QTreeWidgetItem(self.tree, [cat])
        for name, cat, verified, desc in found:
            parent = cats.get(cat) or cats["Custom components"]
            it = QTreeWidgetItem(parent, [name + ("" if verified else "   [unverified]")])
            it.setData(0, Qt.UserRole, name)
            it.setToolTip(0, f"{desc}\nSource: {self.library[name].source if name in self.library else 'custom'}")
        for cat, item in cats.items():
            if text.strip() and item.childCount() == 0:
                item.setHidden(True)
            elif text.strip():
                item.setExpanded(True)

    def _tree_activated(self, item: QTreeWidgetItem, _col=0) -> None:
        name = item.data(0, Qt.UserRole)
        if name:
            self.canvas.arm(name)
            log.info("placing %s: click on the board (Esc to stop)", name)

    def _arm_selected(self) -> None:
        if self.tree.currentItem():
            self._tree_activated(self.tree.currentItem())

    # ----------------------------------------------------------- project ops
    def _set_project(self, project: Project, known: bool, fit: bool = True) -> None:
        self.project = project
        self._db_known = known
        self.canvas.set_project(project, fit)
        i = GRIDS.index(project.board.grid) if project.board.grid in GRIDS else 3
        self.grid_combo.setCurrentIndex(i)
        self.dirty = False
        self.width_spin.setValue(project.rule("default_track_width"))
        self._refresh_info()

    def _refresh_info(self) -> None:
        p = self.project
        summary = self.refresh_connectivity()
        self.setWindowTitle(f"PyPCB Studio - {p.name}{' *' if self.dirty else ''}")
        b = p.board
        self.info.setPlainText(
            f"Project: {p.name}\nBoard: {b.width} x {b.height} mm, {b.thickness} mm, grid {b.grid} mm\n"
            f"Layers: {', '.join(l.name for l in b.layers)}\nComponents: {len(p.components)}\n"
            f"Tracks: {len(p.tracks)}  Vias: {len(p.vias)}\nConnectivity: {summary}\n"
            f"Database: {self.db_path}\nStatus: NOT manufacturing-ready (DRC not run)")

    def new_project(self) -> None:
        if not self._confirm_discard():
            return
        d = NewProjectDialog(self)
        if d.exec() == QDialog.Accepted and d.name.text().strip():
            self.undo_stack = UndoStack()
            self._set_project(Project(name=d.name.text().strip(), board=Board(width=d.w.value(), height=d.h.value())), False)
            log.info("new project %r %.1f x %.1f mm", self.project.name, d.w.value(), d.h.value())

    def open_dialog(self) -> None:
        names = db.list_projects(self.conn)
        if not names:
            QMessageBox.information(self, "Open", "No saved projects in the database yet.")
            return
        name, ok = QInputDialog.getItem(self, "Open project", "Project:", names, 0, False)
        if ok and self._confirm_discard():
            self.open_project_by_name(name)

    def open_project_by_name(self, name: str) -> None:
        self.undo_stack = UndoStack()
        self._set_project(db.load_project(self.conn, name), True)
        log.info("opened %r (%d components)", name, len(self.project.components))

    def save_project(self) -> bool:
        if not self._db_known and self.project.name in db.list_projects(self.conn):
            if QMessageBox.question(self, "Overwrite?", f"Project '{self.project.name}' exists. Overwrite?") != QMessageBox.Yes:
                return False
        try:
            db.save_project(self.conn, self.project)
        except Exception as exc:  # noqa: BLE001 - surface any DB error to the user
            log.exception("save failed")
            QMessageBox.critical(self, "Save failed", str(exc))
            return False
        self._db_known, self.dirty = True, False
        self._refresh_info()
        return True

    def _confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        r = QMessageBox.question(self, "Unsaved changes", "Save changes first?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        return self.save_project() if r == QMessageBox.Save else r == QMessageBox.Discard

    def closeEvent(self, e) -> None:
        if self._confirm_discard():
            logging.getLogger("pypcb").removeHandler(self._handler)
            self.conn.close()
            e.accept()
        else:
            e.ignore()

    def export_json(self) -> None:
        f, _ = QFileDialog.getSaveFileName(self, "Export", f"{self.project.name}.pypcb.json", "JSON (*.json)")
        if f:
            db.export_json(self.project, f)
            log.info("exported %s", f)

    def import_json(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Import", "", "JSON (*.json)")
        if f and self._confirm_discard():
            try:
                self._set_project(db.import_json(f), False)
                self.dirty = True
                self._refresh_info()
            except Exception as exc:  # noqa: BLE001
                QMessageBox.critical(self, "Import failed", str(exc))

    def backup_db(self) -> None:
        f, _ = QFileDialog.getSaveFileName(self, "Backup database", "pypcb_backup.db", "SQLite (*.db)")
        if f:
            db.backup_database(self.conn, f)
            log.info("database backed up to %s", f)

    def restore_db(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Restore database", "", "SQLite (*.db)")
        if not f or QMessageBox.question(self, "Restore", "Replace the current database with this backup?") != QMessageBox.Yes:
            return
        try:
            self.conn.close()
            db.restore_database(f, self.db_path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Restore failed", str(exc))
        self.conn = db.connect(self.db_path)
        db.migrate(self.conn)
        self._fill_tree("")
        log.info("database restored from %s", f)

    # ------------------------------------------------------------- editing
    def _edit(self, fn, keep: list[str] | None = None) -> None:
        self.undo_stack.checkpoint(self.project)
        fn()
        self.dirty = True
        self.canvas.rebuild(keep=keep)
        self._refresh_info()

    def _on_moved(self, snapshot: str) -> None:
        self.undo_stack.push_json(snapshot)
        self.dirty = True
        self._refresh_info()

    def place_component(self, name: str | None, x: float, y: float) -> None:
        if not name:
            return
        fp = self.project.footprints.get(name) or self.library[name]
        ref = self.project.next_ref(fp.ref_prefix)
        self._edit(lambda: self.project.add_component(fp, x, y, self.layer_combo.currentText()), keep=[ref])
        log.info("placed %s (%s) at %.3f, %.3f", ref, name, x, y)

    def _sel(self) -> list[str]:
        return self.canvas.selected_refs()

    def rotate_selected(self) -> None:
        refs = self._sel()
        if refs:
            self._edit(lambda: [setattr(c, "rotation", (c.rotation + 90) % 360) for c in map(self.project.get, refs)], keep=refs)

    def flip_selected(self) -> None:
        refs = self._sel()
        if refs:
            self._edit(lambda: [setattr(c, "layer", "B.Cu" if c.layer == "F.Cu" else "F.Cu") for c in map(self.project.get, refs)], keep=refs)

    def delete_selected(self) -> None:
        refs, tr, vi = self._sel(), self.canvas.selected_tracks(), self.canvas.selected_vias()
        if not (refs or tr or vi):
            return

        def op() -> None:
            for i in sorted(tr, reverse=True):
                del self.project.tracks[i]
            for i in sorted(vi, reverse=True):
                del self.project.vias[i]
            for r in refs:
                self.project.remove(r)

        self._edit(op, keep=[])
        log.info("deleted %d component(s), %d track(s), %d via(s)", len(refs), len(tr), len(vi))

    def undo(self) -> None:
        p = self.undo_stack.undo(self.project)
        if p:
            self._restore(p)

    def redo(self) -> None:
        p = self.undo_stack.redo(self.project)
        if p:
            self._restore(p)

    def _restore(self, p: Project) -> None:
        self.project, self.dirty = p, True
        self.canvas.set_project(p, fit=False)
        self._refresh_info()

    def _toggle_snap(self) -> None:
        self.canvas.snap = self.a_snap.isChecked()

    def _set_grid(self, g: float) -> None:
        self.project.board.grid = g
        self.canvas.grid = g
        self.canvas.viewport().update()

    # --------------------------------------------------------- properties
    def _on_selection(self, refs: list[str]) -> None:
        self._loading = True
        try:
            self._cur = refs[0] if len(refs) == 1 else None
            self.props_panel.setEnabled(self._cur is not None)
            self.pad_table.setRowCount(0)
            if self._cur is None:
                return
            c = self.project.get(self._cur)
            fp = self.project.footprints[c.footprint]
            self.p_ref.setText(c.ref)
            self.p_val.setText(c.value)
            self.p_fp.setText(fp.name + ("" if fp.verified else " [unverified]"))
            self.p_x.setValue(c.x)
            self.p_y.setValue(c.y)
            self.p_rot.setValue(c.rotation)
            self.p_layer.setCurrentText(c.layer)
            self.pad_table.setRowCount(len(fp.pads))
            for i, p in enumerate(fp.pads):
                for j, v in enumerate((p.number, p.shape, p.width, p.height, p.drill, p.type, p.layer, c.pad_nets.get(p.number, ""))):
                    cell = QTableWidgetItem(str(v))
                    if j != 7:
                        cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                    self.pad_table.setItem(i, j, cell)
        finally:
            self._loading = False

    def _apply_props(self) -> None:
        if self._loading or self._cur is None:
            return
        c = self.project.get(self._cur)
        new_ref = self.p_ref.text().strip()
        if new_ref != c.ref and (not new_ref or any(o.ref == new_ref for o in self.project.components)):
            log.error("invalid or duplicate reference %r", new_ref)
            self._on_selection([c.ref])
            return
        new = (new_ref, self.p_val.text(), self.p_x.value(), self.p_y.value(), self.p_rot.value() % 360, self.p_layer.currentText())
        if new == (c.ref, c.value, c.x, c.y, c.rotation, c.layer):
            return
        old_ref = c.ref

        def op() -> None:
            cc = self.project.get(old_ref)
            cc.ref, cc.value, cc.x, cc.y, cc.rotation, cc.layer = new

        self._edit(op, keep=[new_ref])

    # ------------------------------------------------------------- wiring
    def refresh_connectivity(self) -> str:
        """Re-analyse copper connectivity, update ratsnest and the report tabs. Returns a one-line summary."""
        rep = connectivity.analyze(self.project)
        self.report = rep
        self.canvas.ratsnest = [(w.a, w.b) for w in rep.airwires]
        self.canvas.viewport().update()
        lines = []
        for name, st in sorted(rep.nets.items()):
            if st.pads == 0:
                state = "no pads assigned"
            elif st.pads == 1:
                state = "only 1 pad (nothing to connect)"
            else:
                state = "routed" if st.groups <= 1 else f"UNROUTED ({st.groups} separate copper groups)"
            lines.append(f"{name}: {st.pads} pads - {state}")
        for sh in rep.shorts:
            lines.append(f"SHORT between {' and '.join(sh.nets)} near ({sh.where[0]:.2f}, {sh.where[1]:.2f}): {sh.detail}")
        self.conn_view.setPlainText("\n".join(lines) or "No nets yet. Assign a net in the Properties pad table, "
                                    "or press X and draw a track from pad to pad.")
        self.unconn_view.setPlainText("\n".join(f"{w.net}: {w.a_label} -> {w.b_label}" for w in rep.airwires)
                                      or "No unrouted connections.")
        unverified = sorted({c.footprint for c in self.project.components if not self.project.footprints[c.footprint].verified})
        warn = ["NOT manufacturing-ready:", "- DRC has not been run (Milestone 5)",
                "- Gerber/drill export not implemented (Milestone 6)"]
        if rep.airwires:
            warn.append(f"- {len(rep.airwires)} unrouted connection(s)")
        if rep.shorts:
            warn.append(f"- {len(rep.shorts)} SHORT CIRCUIT(S)")
        if unverified:
            warn.append("- Unverified footprints in use: " + ", ".join(unverified))
        self.mfg_view.setPlainText("\n".join(warn))
        if rep.fully_connected:
            return f"{len(rep.nets)} nets, all connected (copper connectivity only; DRC not run)"
        return f"{len(rep.nets)} nets, {len(rep.airwires)} unrouted connection(s), {len(rep.shorts)} short(s)"

    def _toggle_route(self, on: bool) -> None:
        self.canvas.set_route_mode(on)
        if on:
            log.info("Route mode: click a pad (or empty point) to start, click to add corners, click a pad or "
                     "double-click/Enter to finish, V = via + switch layer, Esc/right-click = cancel, X = exit")

    def _route_layer_activated(self, _i: int) -> None:
        if self.canvas.routing_active():
            self.route_layer_combo.setCurrentText(self.canvas.route_layer)
            log.warning("Press V to change layer while routing (it adds a via).")
        else:
            self.canvas.route_layer = self.route_layer_combo.currentText()

    def _on_route_committed(self, draft) -> None:
        snapshot = self.project.model_dump_json()
        res = routing.commit_route(self.project, draft)
        if not res.ok:
            log.error(res.message)
            return
        self.undo_stack.push_json(snapshot)
        self.dirty = True
        self.canvas.rebuild(keep=[])
        self._refresh_info()
        log.info(res.message)

    def _pad_item_changed(self, item) -> None:
        if self._loading or item.column() != 7 or self._cur is None:
            return
        ref, pad, net = self._cur, self.pad_table.item(item.row(), 0).text(), item.text().strip()
        QTimer.singleShot(0, lambda: self._assign_pad_net(ref, pad, net))

    def _assign_pad_net(self, ref: str, pad: str, net: str) -> None:
        try:
            self._edit(lambda: self.project.assign_pad(ref, pad, net), keep=[ref])
            log.info("%s pad %s -> net %s", ref, pad, net or "(none)")
        except (KeyError, ValueError) as exc:
            log.error("net assignment failed: %s", exc)


def _dark(app: QApplication) -> None:
    app.setStyle("Fusion")
    p = QPalette()
    for role, col in ((QPalette.Window, "#2b2d33"), (QPalette.WindowText, "#dcdcdc"), (QPalette.Base, "#1e2025"),
                      (QPalette.AlternateBase, "#2b2d33"), (QPalette.Text, "#dcdcdc"), (QPalette.Button, "#383b43"),
                      (QPalette.ButtonText, "#dcdcdc"), (QPalette.Highlight, "#2f7fd1"), (QPalette.HighlightedText, "#ffffff"),
                      (QPalette.ToolTipBase, "#383b43"), (QPalette.ToolTipText, "#dcdcdc")):
        p.setColor(role, QColor(col))
    app.setPalette(p)


def run() -> None:
    app = QApplication(sys.argv)
    _dark(app)
    log_dir = db.data_dir() / "logs"
    log_dir.mkdir(exist_ok=True)
    fh = logging.FileHandler(log_dir / "pypcb.log", encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger("pypcb").addHandler(fh)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
