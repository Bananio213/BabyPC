"""Small, non-interactive preview of a confirmed manual seating target."""
import math

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget


class DropHint(QWidget):
    """Mark a candidate supplied by the seating runtime, without taking input.

    ``surface`` and ``bounds`` use logical desktop coordinates; bounds have
    exclusive right/bottom edges. The window remains small so that excluding
    it from visual edge detection does not conceal the surrounding desktop.
    """

    TEXT = 'Отпустите — сесть'
    WIDTH = 176
    HEIGHT = 48
    TARGET_GAP = 4
    SEARCH_RADIUS = 56

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool
                         | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(self.TEXT)
        self.setWindowTitle('Место посадки')
        self._point = QPointF()
        self._line = QLineF()
        self._label = QRectF()
        self._label_above = True
        self._text = self.TEXT
        self._confirmed = True
        self._target_world = None

    def show_target(self, surface, x, bounds):
        """Show the landing point, clamping the entire hint to its monitor.

        The caller owns candidate selection and lifetime. Invalid or invisible
        targets hide the hint rather than leaving a stale invitation to drop.
        """
        self._show_at(x, surface.y, bounds, surface.left, surface.right, True)

    def show_search(self, point, bounds):
        """Explain cursor aiming when no supported seating target is selected."""
        x, y = (point.x(), point.y()) if hasattr(point, 'x') else point
        self._show_at(x, y, bounds, bounds.left, bounds.right, False)

    def _show_at(self, x, y, bounds, support_left, support_right, confirmed):
        coordinates = (x, y, support_left, support_right, bounds.left,
                       bounds.top, bounds.right, bounds.bottom)
        if not all(math.isfinite(value) for value in coordinates):
            self.hide()
            return
        left, top = math.ceil(bounds.left), math.ceil(bounds.top)
        right, bottom = math.floor(bounds.right), math.floor(bounds.bottom)
        low, high = max(left, support_left), min(right - 1, support_right)
        if low > high or top >= bottom or not top <= y < bottom:
            self.hide()
            return
        width, height = min(self.WIDTH, right - left), self.HEIGHT
        if width < 12:
            self.hide()
            return
        target_x = max(low, min(high, x))
        target_y = y
        # Capture excludes a whole top-level frame, including transparent
        # pixels. Keep that frame clear of the chosen edge, and keep a search
        # hint outside the entire edge-search band rather than obscuring it.
        clearance = self.TARGET_GAP + (0 if confirmed else self.SEARCH_RADIUS)
        above = math.floor(target_y - clearance - height)
        below = math.ceil(target_y + clearance)
        if above >= top:
            origin_y = above
            self._label_above = True
        elif below + height <= bottom:
            origin_y = below
            self._label_above = False
        else:
            self.hide()
            return
        origin_x = max(left, min(right - width, round(target_x - width / 2)))
        geometry = (origin_x, origin_y, width, height)
        if (self.x(), self.y(), self.width(), self.height()) != geometry:
            self.setGeometry(*geometry)
        self._target_world = QPointF(target_x, target_y)
        marker_x = max(5.0, min(width - 6.0, target_x - origin_x))
        self._point = QPointF(marker_x, height - 5 if self._label_above else 5)
        line_left = max(3.0, self._point.x() - 25)
        line_right = min(width - 3.0, self._point.x() + 25)
        self._line = QLineF(line_left, self._point.y(), line_right, self._point.y())
        label_height = 25
        label_top = 3 if self._label_above else height - label_height - 3
        self._label = QRectF(1, label_top, max(0, width - 2), label_height)
        self._confirmed = confirmed
        self._text = self.TEXT if confirmed else 'Курсор к краю объекта'
        self.setAccessibleName(self._text)
        self.update()
        if not self.isVisible():
            self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor('#62e0ce' if self._confirmed else '#b3c4c9')
        point = self._point
        if self._confirmed:
            painter.setPen(QPen(QColor(15, 50, 47, 220), 5,
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(self._line)
            painter.setPen(QPen(accent, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(self._line)
            direction = -1 if self._label_above else 1
            arrow = QPolygonF([point, point + QPointF(-4, direction * 6),
                               point + QPointF(4, direction * 6)])
            painter.setPen(QPen(QColor('#173b36'), 1))
            painter.setBrush(accent)
            painter.drawPolygon(arrow)
        else:
            painter.setPen(QPen(accent, 1.5))
            painter.drawLine(point + QPointF(-4, 0), point + QPointF(4, 0))
            painter.drawLine(point + QPointF(0, -4), point + QPointF(0, 4))
        painter.setPen(QPen(accent, 1))
        painter.setBrush(QColor(21, 38, 41, 245))
        painter.drawRoundedRect(self._label, 8, 8)
        font = QFont('Segoe UI')
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor('#effffb'))
        painter.drawText(self._label, Qt.AlignmentFlag.AlignCenter, self._text)
