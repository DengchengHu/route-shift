"""Shared Qt select field for the proposal source and map order."""

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QComboBox, QFrame, QProxyStyle, QStyle, QStyleOptionComboBox, QStylePainter


STYLE = """
QComboBox {
    color: #172d37; background: #ffffff; border: 1px solid #aebcc2;
    border-radius: 6px; min-height: 20px; padding: 6px 10px;
}
QComboBox::drop-down {
    subcontrol-origin: padding; subcontrol-position: top right;
    width: 28px; border: none; background: transparent;
}
QComboBox:hover { border-color: #788d97; }
QComboBox:focus, QComboBox[expanded="true"] {
    border-color: #5a8bd2; background: #f5f9ff;
}
QComboBox:disabled {
    color: #647982; background: #edf2f4; border-color: #c4dadd;
}
QComboBox QAbstractItemView {
    color: #172d37; background: #ffffff; border: 1px solid #5a8bd2;
    border-radius: 6px; padding: 4px; outline: 0;
    selection-color: #172d37; selection-background-color: #e8f0fc;
}
QComboBox QAbstractItemView::item { min-height: 24px; padding: 4px 8px; }
QComboBox QAbstractItemView::item:hover { background: #eef4fc; }
"""


class _ListPopupStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_ComboBox_Popup:
            return 0
        return super().styleHint(hint, option, widget, returnData)


class SelectBox(QComboBox):
    def __init__(self, *, minimum_width: int) -> None:
        super().__init__()
        self.popup_style = _ListPopupStyle("Fusion")
        self.popup_style.setParent(self)
        self.setStyle(self.popup_style)
        self.setMinimumWidth(minimum_width)
        self.setProperty("expanded", False)
        self.setStyleSheet(STYLE)
        self.popup = self.view().window()
        if isinstance(self.popup, QFrame):
            self.popup.setFrameShape(QFrame.Shape.NoFrame)
        self.popup.installEventFilter(self)

    def showPopup(self) -> None:
        super().showPopup()
        if not self.popup.isVisible():
            return
        below = self.mapToGlobal(QPoint(0, self.height() + 6))
        above = self.mapToGlobal(QPoint(0, -self.popup.height() - 6))
        screen = self.screen().availableGeometry()
        x = max(screen.left(), min(below.x(), screen.right() - self.popup.width() + 1))
        y = below.y() if below.y() + self.popup.height() <= screen.bottom() + 1 else above.y()
        y = max(screen.top(), min(y, screen.bottom() - self.popup.height() + 1))
        self.popup.move(x, y)
        self.set_expanded(True)

    def eventFilter(self, watched, event) -> bool:
        if watched is getattr(self, "popup", None) and event.type() == QEvent.Type.Hide:
            self.set_expanded(False)
        return super().eventFilter(watched, event)

    def set_expanded(self, expanded: bool) -> None:
        if self.property("expanded") != expanded:
            self.setProperty("expanded", expanded)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def paintEvent(self, event) -> None:
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.subControls = QStyle.SubControl.SC_ComboBoxFrame | QStyle.SubControl.SC_ComboBoxEditField
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        expanded = self.property("expanded")
        color = "#3969a8" if expanded else "#536973"
        if not self.isEnabled():
            color = "#819399"
        pen = QPen(QColor(color), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        center = QPointF(self.width() - 17, self.height() / 2)
        slope = -2.3 if expanded else 2.3
        painter.drawPolyline(QPolygonF([
            center + QPointF(-4.3, -slope),
            center + QPointF(0, slope),
            center + QPointF(4.3, -slope),
        ]))
        painter.end()
