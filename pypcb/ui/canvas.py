"""PCB canvas: QGraphicsView/QGraphicsScene. Scene units are millimetres (Y down)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene, QGraphicsView

from .. import connectivity
from ..geometry import pad_center, pad_shape, transform_point
from ..models import Component, Footprint, Project, Track, Via
from ..routing import RouteDraft, Segment, dogleg, hit_pad

COL = dict(bg="#1b1d23", board="#23262e", edge="#d9d34a", grid="#4a5060", top="#c83c3c", bottom="#3c6fc8",
           silk="#e6e6e6", court="#b84fb8", drill="#111111", sel="#4fc3f7",
           via="#b8a040", rats="#e8d44d")


class TrackItem(QGraphicsItem):
    def __init__(self, track: Track) -> None:
        super().__init__()
        self.track = track
        self.setZValue(0.9 if track.layer == "F.Cu" else 0.4)
        self.setToolTip(f"Track {track.layer}  {track.width} mm  net: {track.net or '(none)'}")

    def boundingRect(self) -> QRectF:
        t, margin = self.track, self.track.width / 2 + 0.1
        return QRectF(min(t.x1, t.x2) - margin, min(t.y1, t.y2) - margin,
                      abs(t.x2 - t.x1) + 2 * margin, abs(t.y2 - t.y1) + 2 * margin)

    def shape(self) -> QPainterPath:
        path = QPainterPath(QPointF(self.track.x1, self.track.y1))
        path.lineTo(self.track.x2, self.track.y2)
        stroker = QPainterPathStroker()
        stroker.setWidth(max(self.track.width, 0.2))
        stroker.setCapStyle(Qt.RoundCap)
        return stroker.createStroke(path)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        track = self.track
        color = COL["top"] if track.layer == "F.Cu" else COL["bottom"]
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(color), track.width, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(track.x1, track.y1), QPointF(track.x2, track.y2))


class ViaItem(QGraphicsItem):
    def __init__(self, via: Via) -> None:
        super().__init__()
        self.via = via
        self.setZValue(1.5)
        self.setToolTip(f"Via {via.drill}/{via.diameter} mm  net: {via.net or '(none)'}")

    def boundingRect(self) -> QRectF:
        radius = self.via.diameter / 2 + 0.1
        return QRectF(self.via.x - radius, self.via.y - radius, radius * 2, radius * 2)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        via = self.via
        center = QPointF(via.x, via.y)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COL["via"]))
        painter.drawEllipse(center, via.diameter / 2, via.diameter / 2)
        painter.setBrush(QColor(COL["drill"]))
        painter.drawEllipse(center, via.drill / 2, via.drill / 2)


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
            self._pads.append((poly, QPointF(cx, cy), pad.drill, pad.label or pad.number))
        self._silk = [(QPointF(*transform_point(a, b, rot, mir)), QPointF(*transform_point(c, d, rot, mir)))
                      for a, b, c, d in fp.silkscreen]
        x1, y1, x2, y2 = fp.courtyard
        self._court = QPolygonF([QPointF(*transform_point(x, y, rot, mir)) for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))])
        self._rect = self._court.boundingRect().adjusted(-2.5, -2.5, 2.5, 0.5)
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
        for poly, _, _, _ in self._pads:
            p.drawPolygon(poly)
        p.setBrush(QColor(COL["drill"]))
        for _, c, drill, _ in self._pads:
            if drill > 0:
                p.drawEllipse(c, drill / 2, drill / 2)
        p.setPen(QPen(QColor(COL["silk"]), 0.15, Qt.SolidLine, Qt.RoundCap))
        for a, b in self._silk:
            p.drawLine(a, b)
        p.save()
        p.scale(0.1, 0.1)
        pad_font = QFont()
        pad_font.setPixelSize(8)
        p.setFont(pad_font)
        p.setPen(QColor("#ffffff"))
        for _, center, _, label in self._pads:
            p.drawText(QPointF((center.x() - 0.25) * 10, (center.y() + 0.12) * 10), label)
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


class PCBCanvas(QGraphicsView):
    selection_changed = Signal(list)   # list[str] of refs
    moved = Signal(str)                # pre-move project snapshot (JSON) for undo
    place_requested = Signal(float, float)
    cursor_moved = Signal(float, float)
    route_committed = Signal(object)
    route_layer_changed = Signal(str)
    route_mode_changed = Signal(bool)
    message = Signal(str)

    def __init__(self) -> None:
        scene = QGraphicsScene()
        super().__init__(scene)
        self._scene = scene  # keep a Python reference, otherwise Qt may delete it
        self.project: Project | None = None
        self.grid, self.snap, self.armed = 1.0, True, None
        self._rebuilding, self._pan, self._pre = False, None, None
        self.ratsnest: list[tuple[tuple[float, float], tuple[float, float]]] = []
        self.mode = "select"
        self.route_layer = "F.Cu"
        self.track_width = 0.25
        self.route45 = True
        self._draft: RouteDraft | None = None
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
        self.rebuild(keep=[])
        if fit:
            self.fit_board()

    def selected_refs(self) -> list[str]:
        return [i.comp.ref for i in self.scene().selectedItems() if isinstance(i, ComponentItem)]

    def select_refs(self, refs: list[str]) -> None:
        for i in self.scene().items():
            if isinstance(i, ComponentItem):
                i.setSelected(i.comp.ref in refs)

    def rebuild(self, keep: list[str] | None = None) -> None:
        keep_set = set(self.selected_refs() if keep is None else keep)
        self._rebuilding = True
        sc = self.scene()
        sc.clear()
        if self.project:
            for c in self.project.components:
                item = ComponentItem(c, self.project.footprints[c.footprint], self)
                sc.addItem(item)
                item.setSelected(c.ref in keep_set)
            for track in self.project.tracks:
                sc.addItem(TrackItem(track))
            for via in self.project.vias:
                sc.addItem(ViaItem(via))
            self.ratsnest = [(wire.a, wire.b) for wire in connectivity.analyze(self.project).airwires]
            b = self.project.board
            sc.setSceneRect(-b.width, -b.height, 3 * b.width, 3 * b.height)
        self._rebuilding = False
        self.viewport().update()
        self.selection_changed.emit(self.selected_refs())

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(COL["rats"]), 1, Qt.DotLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        for start, end in self.ratsnest:
            painter.drawLine(QPointF(*start), QPointF(*end))
        draft = self._draft
        if draft is None:
            return
        segments = [(s.layer, (s.x1, s.y1), (s.x2, s.y2)) for s in draft.segments]
        live_points = dogleg(self._last, self._cursor) if self.route45 else [self._cursor]
        previous = self._last
        for point in live_points:
            segments.append((self.route_layer, previous, point))
            previous = point
        for layer, start, end in segments:
            color = QColor(COL["top"] if layer == "F.Cu" else COL["bottom"])
            color.setAlpha(180)
            painter.setPen(QPen(color, draft.width, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(*start), QPointF(*end))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COL["via"]))
        for x, y in draft.vias:
            painter.drawEllipse(QPointF(x, y), 0.4, 0.4)

    def fit_board(self) -> None:
        if self.project:
            b = self.project.board
            self.fitInView(QRectF(-5, -5, b.width + 10, b.height + 10), Qt.KeepAspectRatio)

    def arm(self, footprint_name: str | None) -> None:
        self.armed = footprint_name
        self.setCursor(Qt.CrossCursor if footprint_name or self.mode == "route" else Qt.ArrowCursor)

    def set_route_mode(self, enabled: bool) -> None:
        self.cancel_route()
        self.mode = "route" if enabled else "select"
        self.setDragMode(QGraphicsView.NoDrag if enabled else QGraphicsView.RubberBandDrag)
        self.setCursor(Qt.CrossCursor if enabled else Qt.ArrowCursor)
        if enabled:
            self.arm(None)
            self.scene().clearSelection()
        self.route_mode_changed.emit(enabled)

    def set_route_layer(self, layer: str) -> None:
        self.route_layer = layer
        self.route_layer_changed.emit(layer)

    def route_click(self, raw: QPointF, snapped: QPointF) -> None:
        hit = hit_pad(self.project, raw.x(), raw.y()) if self.project else None
        target = (snapped.x(), snapped.y())
        if hit:
            comp, pad = hit
            target = pad_center(pad, comp.rotation, comp.mirrored, comp.x, comp.y)
        if self._draft is None:
            if hit and hit[1].type == "smd":
                self.set_route_layer(hit[0].layer)
            self._draft = RouteDraft(width=self.track_width, start=target)
            self._last = target
            self.viewport().update()
            return
        if hit and hit[1].type == "smd" and hit[0].layer != self.route_layer:
            self.message.emit(
                f"Pad {hit[0].ref}-{hit[1].number} is on {hit[0].layer}; press V to add a via and switch layers."
            )
            return
        self._extend(target)
        if hit:
            self.finish_route()

    def _extend(self, target: tuple[float, float]) -> None:
        points = dogleg(self._last, target) if self.route45 else [target]
        previous = self._last
        for point in points:
            if math.dist(previous, point) > 1e-9:
                self._draft.segments.append(Segment(self.route_layer, *previous, *point))
                previous = point
        self._last = target
        self.viewport().update()

    def route_via(self) -> None:
        if self._draft is None:
            self.message.emit("Start a route before placing a via.")
            return
        self._draft.vias.append(self._last)
        self.set_route_layer("B.Cu" if self.route_layer == "F.Cu" else "F.Cu")
        self.viewport().update()

    def finish_route(self) -> None:
        draft, self._draft = self._draft, None
        self.viewport().update()
        if draft and draft.segments:
            self.route_committed.emit(draft)
        elif draft:
            self.message.emit("Route cancelled: no track segments were drawn.")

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
            self.finish_route()
            return
        super().mouseDoubleClickEvent(e)

    def mouseMoveEvent(self, e) -> None:
        s = self._snapped(e.position())
        self.cursor_moved.emit(s.x(), s.y())
        if self._draft is not None:
            self._cursor = (s.x(), s.y())
            self.viewport().update()
        if self._pan is not None:
            d = e.position() - self._pan
            self._pan = e.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MiddleButton:
            self._pan = None
            self.setCursor(Qt.CrossCursor if self.armed else Qt.ArrowCursor)
            return
        super().mouseReleaseEvent(e)
        if self._pre is not None and self.project and self.project.model_dump_json() != self._pre:
            self.moved.emit(self._pre)
        self._pre = None

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.arm(None)
            self.cancel_route()
            if self.mode == "route":
                self.set_route_mode(False)
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self._draft is not None:
            self.finish_route()
        elif e.key() == Qt.Key_V and self.mode == "route":
            self.route_via()
        super().keyPressEvent(e)
