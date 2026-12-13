"""Draw the synthetic scenario and courier routes on a Qt canvas."""

from math import hypot

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget


ROUTE_COLORS = ("#265ec6", "#08796d", "#a34e13", "#8156a8")


class RouteMap(QWidget):
    order_selected = pyqtSignal(str)

    def __init__(self, scenario: dict):
        super().__init__()
        self.setMinimumHeight(205)
        self.setAccessibleName("配送路线示意图")
        self.couriers = scenario["couriers"]
        self.orders = scenario["orders"]
        self.coordinates = scenario["map_points"]
        self.starts = {courier["start"]: courier["name"] for courier in self.couriers.values()}
        self.colors = {
            courier_id: ROUTE_COLORS[index % len(ROUTE_COLORS)]
            for index, courier_id in enumerate(self.couriers)
        }
        xs, ys = zip(*self.coordinates.values())
        self.bounds = (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        self.routes: dict[str, list[str]] = {}
        self.owners: dict[str, str] = {}
        self.selected_order = ""

    def set_plan(self, routes: dict[str, list[str]], selected_order: str) -> None:
        self.routes = routes
        self.owners = {order: courier for courier, route in routes.items() for order in route}
        self.selected_order = selected_order
        self.update()

    def point_positions(self) -> dict[str, QPointF]:
        left, bottom, width, height = self.bounds
        area = QRectF(self.rect()).adjusted(32, 35, -32, -28)
        return {
            name: QPointF(
                area.left() + (x - left) / (width or 1) * area.width(),
                area.bottom() - (y - bottom) / (height or 1) * area.height(),
            )
            for name, (x, y) in self.coordinates.items()
        }

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#dce9e7")))
        painter.setBrush(QColor("#f4f9f7"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)

        painter.setPen(QPen(QColor("#e1ece9")))
        for x in range(18, self.width() - 12, 27):
            for y in range(18, self.height() - 12, 27):
                painter.drawPoint(x, y)

        positions = self.point_positions()
        highlighted_courier = self.owners.get(self.selected_order)
        for courier_id, route in self.routes.items():
            stops = [self.couriers[courier_id]["start"], *route]
            color = QColor(self.colors[courier_id])
            highlighted = courier_id == highlighted_courier
            if highlighted_courier and not highlighted:
                color.setAlpha(93)
            for source, target in zip(stops, stops[1:]):
                self.draw_leg(painter, positions[source], positions[target], color, 3.7 if highlighted else 2.5)

        for point, name in self.starts.items():
            painter.setPen(QPen(QColor("#34505a"), 1.5))
            painter.setBrush(QColor("#ffffff"))
            position = positions[point]
            painter.drawRoundedRect(QRectF(position.x() - 5, position.y() - 5, 10, 10), 2, 2)
            self.draw_label(painter, position, f"{name}起点")
        for order_id, order in self.orders.items():
            point = positions[order_id]
            color = QColor(self.colors.get(self.owners.get(order_id), "#586b72"))
            selected = order_id == self.selected_order
            urgent = order.get("deadline_time") is not None and order.get("urgent", True)
            if selected or urgent:
                painter.setPen(QPen(color, 1.5 if urgent else 0))
                painter.setBrush(QColor("#ffffff"))
                painter.drawEllipse(point, 10 if selected else 8, 10 if selected else 8)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(point, 5, 5)
            self.draw_label(painter, point, order_id, selected)
        painter.end()

    @staticmethod
    def draw_leg(painter: QPainter, start: QPointF, end: QPointF, color: QColor, width: float) -> None:
        pen = QPen(color)
        pen.setWidthF(width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(start, end)
        dx, dy = end.x() - start.x(), end.y() - start.y()
        length = hypot(dx, dy)
        if length < 25:
            return
        ux, uy = dx / length, dy / length
        tip = start + QPointF(dx * 0.65, dy * 0.65)
        base = tip - QPointF(ux * 8, uy * 8)
        side = QPointF(-uy * 4, ux * 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([tip, base + side, base - side]))

    @staticmethod
    def draw_label(painter: QPainter, point: QPointF, text: str, selected: bool = False) -> None:
        painter.save()
        font = painter.font()
        font.setBold(selected)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(text) + 8
        rect = QRectF(point.x() - width / 2, point.y() - 29, width, 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#f4f9f7"))
        painter.drawRoundedRect(rect, 3, 3)
        painter.setPen(QColor("#173847"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            positions = self.point_positions()
            cursor = event.position()
            for order_id in self.orders:
                point = positions[order_id]
                hit_area = QRectF(point.x() - 15, point.y() - 30, 30, 44)
                if hit_area.contains(cursor):
                    self.order_selected.emit(order_id)
                    event.accept()
                    return
        super().mousePressEvent(event)
