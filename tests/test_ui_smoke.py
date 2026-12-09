import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def test_place_edit_save_reopen(tmp_path):
    app = QApplication.instance() or QApplication([])
    from pypcb.ui.main_window import MainWindow

    w = MainWindow(tmp_path / "ui.db")
    w.place_component("DIP-8", 20, 30)
    w.place_component("R_0603", 50, 40)
    w.canvas.select_refs(["U1"])
    w.rotate_selected()
    w.canvas.select_refs(["R1"])
    w.flip_selected()
    assert w.project.get("U1").rotation == 90 and w.project.get("R1").layer == "B.Cu"
    w.undo()
    assert w.project.get("R1").layer == "F.Cu"
    w.redo()
    snapshot = w.project.model_dump()
    assert w.save_project()
    w.open_project_by_name("Untitled")
    assert w.project.model_dump() == snapshot
    assert len(w.canvas.scene().items()) == 2
    w.dirty = False
    w.close()


def test_assign_route_and_persist_net(tmp_path):
    app = QApplication.instance() or QApplication([])
    from pypcb import connectivity
    from pypcb.ui.main_window import MainWindow

    w = MainWindow(tmp_path / "routing.db")
    w.place_component("R_0603", 20, 20)
    w.place_component("R_0603", 30, 20)
    w.canvas.select_refs(["R1"])
    w.pad_table.item(1, 7).setText("SIG")
    w.canvas.select_refs(["R2"])
    w.pad_table.item(0, 7).setText("SIG")

    report = connectivity.analyze(w.project)
    assert len(report.airwires) == 1
    wire = report.airwires[0]
    w.show()
    app.processEvents()
    w.canvas.set_route_mode(True)
    for point in (wire.a, wire.b):
        canvas_pos = w.canvas.mapFromScene(QPointF(*point))
        QTest.mouseClick(w.canvas.viewport(), Qt.LeftButton, Qt.NoModifier, canvas_pos)
    assert connectivity.analyze(w.project).airwires == []
    assert len(w.canvas.scene().items()) == 3

    snapshot = w.project.model_dump()
    assert w.save_project()
    w.open_project_by_name("Untitled")
    assert w.project.model_dump() == snapshot
    w.dirty = False
    w.close()


def test_board_resize_and_editable_battery_polarity_labels(tmp_path):
    app = QApplication.instance() or QApplication([])
    from pypcb.ui.main_window import MainWindow

    w = MainWindow(tmp_path / "board-size.db")
    w.set_board_size(120, 90)
    assert (w.project.board.width, w.project.board.height) == (120, 90)
    w.undo()
    assert (w.project.board.width, w.project.board.height) == (160, 110)

    w.place_component("Battery_2P_5.08mm", 20, 20)
    w.canvas.select_refs(["J1"])
    assert [w.pad_table.item(row, 8).text() for row in range(2)] == ["+", "-"]
    w.pad_table.item(0, 8).setText("BAT+")
    footprint = w.project.footprints[w.project.get("J1").footprint]
    assert footprint.pads[0].label == "BAT+"

    snapshot = w.project.model_dump()
    assert w.save_project()
    w.open_project_by_name("Untitled")
    assert w.project.model_dump() == snapshot
    w.dirty = False
    w.close()
