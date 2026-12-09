"""PCB canvas: QGraphicsView/QGraphicsScene. Scene units are millimetres (Y down)."""
from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene, QGraphicsView

from pypcb.geometry import pad_center, pad_shape, transform_point
from pypcb.models import Component, Footprint, Project, Track, Via
from pypcb.routing import RouteDraft, Segment, dogleg, hit_pad

COL = dict(bg="#1b1d23", board="#23262e", edge="#d9d34a", grid="#4a5060", top="#c83c3c", bottom="#3c6fc8",
           silk="#e6e6e6", court="#b84fb8", drill="#111111", sel="#4fc3f7",
           via="#b8a040", rats="#e8d44d")


class ComponentItem(QGraphicsItem):
    """Local coords = footprint coords with rotation/mirror applied; item position = component (x, y)."""

    def __init__(self, comp: Component, fp: Footprint, canvas: "PCBCanvas") -> None:
        super().__init__()
        self.comp, self.fp, self.canvas = comp, fp, canvas
        rot, mir = comp.rotation, comp.mirrored
        self._pads = []
        for pad in fp.pads:
            poly = QPolygonF([QPointF(x, y) for x, y in pad_shape(pad, rot, mir).exterior.coords])
            cx, cy = transform_point(pad.x, pad.y, rot, mir)
            self._pads.append((poly, QPointF(cx, cy), pad.drill))
        self._silk = [(QPointF(*transform_point(a, b, rot, mir)), QPointF(*transform_point(c, d, rot, mir)))
                      for a, b, c, d in fp.silkscreen]
        self._nets = []
        for pad in fp.pads:
            net = comp.pad_nets.get(pad.number)
            if net:
                self._nets.append((QPointF(*transform_point(pad.x, pad.y, rot, mir)), net))
        x1, y1, x2, y2 = fp.courtyard
        self._court = QPolygonF([QPointF(*transform_point(x, y, rot, mir)) for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))])
        self._rect = self._court.boundingRect().adjusted(-0.5, -2.5, 0.5, 0.5)
        self.setPos(comp.x, comp.y)  # before flags: avoid snapping during construction
        self.setZValue(1.0 if comp.layer == "F.Cu" else 0.5)
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemSendsGeometryChanges)

    def boundingRect(self) -> QRectF:
        return self._rect

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addPolygon(self._court)
        return path

    def paint(self, p: QPainter, option, widget=None) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(COL["top"] if self.comp.layer == "F.Cu" else COL["bottom"]))
        for poly, _, _ in self._pads:
            p.drawPolygon(poly)
        p.setBrush(QColor(COL["drill"]))
        for _, c, drill in self._pads:
            if drill > 0:
                p.drawEllipse(c, drill / 2, drill / 2)
        p.setPen(QPen(QColor(COL["silk"]), 0.15, Qt.SolidLine, Qt.RoundCap))
        for a, b in self._silk:
            p.drawLine(a, b)
        if self._nets:
            p.save()
            p.scale(0.1, 0.1)
            nf = QFont()
            nf.setPixelSize(6)
            p.setFont(nf)
            p.setPen(QColor("#ffffff"))
            for c, n in self._nets:
                p.drawText(QPointF(c.x() * 10 - len(n[:10]) * 1.8, c.y() * 10 + 2), n[:10])
            p.restore()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(COL["sel"] if self.isSelected() else COL["court"]), 0.12 if self.isSelected() else 0.05,
                      Qt.SolidLine if self.isSelected() else Qt.DashLine))
        p.drawPolygon(self._court)
        r = self._court.boundingRect()
        p.save()
        p.scale(0.1, 0.1)
        f = QFont()
        f.setPixelSize(10)
        p.setFont(f)
        p.setPen(QColor(COL["silk"]))
        p.drawText(QPointF(r.left() * 10, (r.top() - 0.4) * 10), f"{self.comp.ref}  {self.comp.value}".strip())
        p.restore()

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.canvas.snap:
            g = self.canvas.grid
            return QPointF(round(value.x() / g) * g, round(value.y() / g) * g)
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.comp.x, self.comp.y = value.x(), value.y()
        return super().itemChange(change, value)


class TrackItem(QGraphicsItem):
    """Copper track segment. `idx` is its index in project.tracks (valid until the next rebuild)."""

    def __init__(self, idx: int, t: Track) -> None:
        super().__init__()
        self.idx, self.t = idx, t
        self.setZValue(0.9 if t.layer == "F.Cu" else 0.4)
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setToolTip(f"Track {t.layer}  {t.width} mm  net: {t.net or '(none)'}")

    def boundingRect(self) -> QRectF:
        t, m = self.t, self.t.width / 2 + 0.3
        return QRectF(min(t.x1, t.x2) - m, min(t.y1, t.y2) - m, abs(t.x2 - t.x1) + 2 * m, abs(t.y2 - t.y1) + 2 * m)

    def shape(self) -> QPainterPath:
        path = QPainterPath(QPointF(self.t.x1, self.t.y1))
        path.lineTo(self.t.x2, self.t.y2)
        st = QPainterPathStroker()
        st.setWidth(max(self.t.width, 0.5))
        st.setCapStyle(Qt.RoundCap)
        return st.createStroke(path)

    def paint(self, p: QPainter, option, widget=None) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        t = self.t
        if self.isSelected():
            p.setPen(QPen(QColor(COL["sel"]), t.width + 0.25, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(t.x1, t.y1), QPointF(t.x2, t.y2))
        p.setPen(QPen(QColor(COL["top"] if t.layer == "F.Cu" else COL["bottom"]), t.width, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(t.x1, t.y1), QPointF(t.x2, t.y2))


class ViaItem(QGraphicsItem):
    def __init__(self, idx: int, v: Via) -> None:
        super().__init__()
        self.idx, self.v = idx, v
        self.setZValue(1.5)
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setToolTip(f"Via {v.drill}/{v.diameter} mm  net: {v.net or '(none)'}")

    def boundingRect(self) -> QRectF:
        r = self.v.diameter / 2 + 0.2
        return QRectF(self.v.x - r, self.v.y - r, 2 * r, 2 * r)

    def paint(self, p: QPainter, option, widget=None) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        v, c = self.v, QPointF(self.v.x, self.v.y)
        p.setPen(QPen(QColor(COL["sel"]), 0.12) if self.isSelected() else Qt.NoPen)
        p.setBrush(QColor(COL["via"]))
        p.drawEllipse(c, v.diameter / 2, v.diameter / 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(COL["drill"]))
        p.drawEllipse(c, v.drill / 2, v.drill / 2)


class PCBCanvas(QGraphicsView):
    selection_changed = Signal(list)   # list[str] of refs
    moved = Signal(str)                # pre-move project snapshot (JSON) for undo
    place_requested = Signal(float, float)
    cursor_moved = Signal(float, float)
    route_committed = Signal(object)   # routing.RouteDraft
    route_layer_changed = Signal(str)
    message = Signal(str)

    def __init__(self) -> None:
        scene = QGraphicsScene()
        super().__init__(scene)
        self._scene = scene  # keep a Python reference, otherwise Qt may delete it
        self.project: Optional[Project] = None
        self.grid, self.snap, self.armed = 1.0, True, None
        self._rebuilding, self._pan, self._pre = False, None, None
        self.mode = "select"
        self.route_layer, self.track_width, self.route45 = "F.Cu", 0.25, True
        self.ratsnest: list = []
        self._draft: Optional[RouteDraft] = None
        self._last = (0.0, 0.0)
        self._cursor = (0.0, 0.0)
        self.setRenderHint(QPainter.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setMouseTracking(True)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.scale(6, 6)
        scene.selectionChanged.connect(self._on_scene_selection)

    def _on_scene_selection(self) -> None:
        try:
            if not self._rebuilding:
                self.selection_changed.emit(self.selected_refs())
        except RuntimeError:  # view already destroyed during interpreter/window teardown
            pass

    # ---- project / scene
    def set_project(self, project: Project, fit: bool = True) -> None:
        self.project = project
        self.grid = project.board.grid
        self.cancel_route()
        self.rebuild(keep=[])
        if fit:
            self.fit_board()

    def selected_refs(self) -> list:
        return [i.comp.ref for i in self.scene().selectedItems() if isinstance(i, ComponentItem)]

    def selected_tracks(self) -> list:
        return [i.idx for i in self.scene().selectedItems() if isinstance(i, TrackItem)]

    def selected_vias(self) -> list:
        return [i.idx for i in self.scene().selectedItems() if isinstance(i, ViaItem)]

    def select_refs(self, refs: list) -> None:
        for i in self.scene().items():
            if isinstance(i, ComponentItem):
                i.setSelected(i.comp.ref in refs)

    def rebuild(self, keep: Optional[list] = None) -> None:
        keep_set = set(self.selected_refs() if keep is None else keep)
        self._rebuilding = True
        sc = self.scene()
        sc.clear()
        if self.project:
            for c in self.project.components:
                item = ComponentItem(c, self.project.footprints[c.footprint], self)
                sc.addItem(item)
                item.setSelected(c.ref in keep_set)
            for i, t in enumerate(self.project.tracks):
                sc.addItem(TrackItem(i, t))
            for i, v in enumerate(self.project.vias):
                sc.addItem(ViaItem(i, v))
            b = self.project.board
            sc.setSceneRect(-b.width, -b.height, 3 * b.width, 3 * b.height)
        self._rebuilding = False
        self.viewport().update()
        self.selection_changed.emit(self.selected_refs())

    def fit_board(self) -> None:
        if self.project:
            b = self.project.board
            self.fitInView(QRectF(-5, -5, b.width + 10, b.height + 10), Qt.KeepAspectRatio)

    def arm(self, footprint_name: Optional[str]) -> None:
        self.armed = footprint_name
        self.setCursor(Qt.CrossCursor if footprint_name or self.mode == "route" else Qt.ArrowCursor)

    # ---- routing tool
    def set_route_mode(self, on: bool) -> None:
        self.cancel_route()
        self.mode = "route" if on else "select"
        self.setDragMode(QGraphicsView.NoDrag if on else QGraphicsView.RubberBandDrag)
        self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)
        if on:
            self.armed = None
            self.scene().clearSelection()

    def routing_active(self) -> bool:
        return self._draft is not None

    def set_route_layer(self, layer: str) -> None:
        self.route_layer = layer
        self.route_layer_changed.emit(layer)

    def route_click(self, raw: QPointF, snapped: QPointF) -> None:
        """One left-click in route mode. `raw` = exact scene point (for pad hit-testing), `snapped` = grid point."""
        hit = hit_pad(self.project, raw.x(), raw.y(), None)
        target = (snapped.x(), snapped.y())
        if hit:
            comp, pad = hit
            target = pad_center(pad, comp.rotation, comp.mirrored, comp.x, comp.y)
        if self._draft is None:
            if hit and hit[1].type == "smd" and hit[0].layer != self.route_layer:
                self.set_route_layer(hit[0].layer)
            self._draft = RouteDraft(width=self.track_width, start=target)
            self._last = target
            self.viewport().update()
            return
        if hit and hit[1].type == "smd" and hit[0].layer != self.route_layer:
            self.message.emit(f"Pad {hit[0].ref}-{hit[1].number} is on {hit[0].layer}; press V to switch layer "
                              f"(adds a via) before ending on it.")
            return
        self._extend(target)
        if hit:
            self.finish_route()

    def _extend(self, target: tuple) -> None:
        pts = dogleg(self._last, target) if self.route45 else [target]
        p = self._last
        for q in pts:
            if abs(q[0] - p[0]) + abs(q[1] - p[1]) > 1e-9:
                self._draft.segments.append(Segment(self.route_layer, p[0], p[1], q[0], q[1]))
                p = q
        self._last = target
        self.viewport().update()

    def route_via(self) -> None:
        """Place a via at the last routed point and continue on the opposite layer."""
        if self._draft is None:
            return
        self._draft.vias.append(self._last)
        self.set_route_layer("B.Cu" if self.route_layer == "F.Cu" else "F.Cu")
        self.viewport().update()

    def finish_route(self) -> None:
        d, self._draft = self._draft, None
        self.viewport().update()
        if d is not None and d.segments:
            self.route_committed.emit(d)
        elif d is not None:
            self.message.emit("Route cancelled (no segments drawn).")

    def cancel_route(self) -> None:
        self._draft = None
        self.viewport().update()

    # ---- painting
    def drawBackground(self, p: QPainter, rect: QRectF) -> None:
        p.fillRect(rect, QColor(COL["bg"]))
        if not self.project:
            return
        b = self.project.board
        board = QRectF(0, 0, b.width, b.height)
        p.fillRect(board, QColor(COL["board"]))
        step, scale = self.grid, self.transform().m11()
        while step * scale < 7 or (b.width / step) * (b.height / step) > 60000:
            step *= 2
        pen = QPen(QColor(COL["grid"]), 2)
        pen.setCosmetic(True)
        p.setPen(pen)
        vis = rect.intersected(board)
        x0, y0 = math.ceil(vis.left() / step) * step, math.ceil(vis.top() / step) * step
        pts, y = QPolygonF(), y0
        while y <= vis.bottom():
            x = x0
            while x <= vis.right():
                pts.append(QPointF(x, y))
                x += step
            y += step
        p.drawPoints(pts)
        p.setPen(QPen(QColor(COL["edge"]), 0.2))
        p.setBrush(Qt.NoBrush)
        p.drawRect(board)

    def drawForeground(self, p: QPainter, rect: QRectF) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(COL["rats"]), 1, Qt.DotLine)
        pen.setCosmetic(True)
        p.setPen(pen)
        for a, b in self.ratsnest:
            p.drawLine(QPointF(*a), QPointF(*b))
        d = self._draft
        if d is None:
            return
        segs = [(s.layer, (s.x1, s.y1), (s.x2, s.y2)) for s in d.segments]
        live = dogleg(self._last, self._cursor) if self.route45 else [self._cursor]
        a = self._last
        for q in live:
            segs.append((self.route_layer, a, q))
            a = q
        for layer, a, b in segs:
            col = QColor(COL["top"] if layer == "F.Cu" else COL["bottom"])
            col.setAlpha(170)
            p.setPen(QPen(col, d.width, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(*a), QPointF(*b))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(COL["via"]))
        for x, y in d.vias:
            p.drawEllipse(QPointF(x, y), 0.4, 0.4)

    # ---- interaction
    def _snapped(self, pos: QPointF) -> QPointF:
        s = self.mapToScene(pos.toPoint())
        if self.snap:
            g = self.grid
            return QPointF(round(s.x() / g) * g, round(s.y() / g) * g)
        return s

    def wheelEvent(self, e) -> None:
        f = 1.15 ** (e.angleDelta().y() / 120)
        if 0.5 < self.transform().m11() * f < 400:
            self.scale(f, f)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MiddleButton:
            self._pan = e.position()
            self.setCursor(Qt.ClosedHandCursor)
            return
        if e.button() == Qt.RightButton and (self.armed or self._draft is not None):
            self.arm(None)
            self.cancel_route()
            return
        if e.button() == Qt.LeftButton and self.mode == "route" and self.project:
            self.route_click(self.mapToScene(e.position().toPoint()), self._snapped(e.position()))
            return
        if e.button() == Qt.LeftButton and self.armed:
            s = self._snapped(e.position())
            self.place_requested.emit(s.x(), s.y())
            return
        if e.button() == Qt.LeftButton and self.project:
            self._pre = self.project.model_dump_json()
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:
        if self.mode == "route":
            if self._draft is not None:
                self.finish_route()
            return
        super().mouseDoubleClickEvent(e)

    def mouseMoveEvent(self, e) -> None:
        s = self._snapped(e.position())
        self.cursor_moved.emit(s.x(), s.y())
        if self._pan is not None:
            d = e.position() - self._pan
            self._pan = e.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        if self._draft is not None:
            self._cursor = (s.x(), s.y())
            self.viewport().update()
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MiddleButton:
            self._pan = None
            self.setCursor(Qt.CrossCursor if (self.armed or self.mode == "route") else Qt.ArrowCursor)
            return
        super().mouseReleaseEvent(e)
        if self._pre is not None and self.project and self.project.model_dump_json() != self._pre:
            self.moved.emit(self._pre)
        self._pre = None

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.arm(None)
            self.cancel_route()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self._draft is not None:
            self.finish_route()
        super().keyPressEvent(e)
