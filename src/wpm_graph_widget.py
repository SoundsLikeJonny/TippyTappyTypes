#      TippyTappyTypes is a minimal typing test software that sits in the corner of your screen while you work!
#      Copyright (C) 2026 Jon Evans
#
#      This program is free software: you can redistribute it and/or modify
#      it under the terms of the GNU General Public License as published by
#      the Free Software Foundation, either version 3 of the License, or
#      (at your option) any later version.
#
#      This program is distributed in the hope that it will be useful,
#      but WITHOUT ANY WARRANTY; without even the implied warranty of
#      MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#      GNU General Public License for more details.
#
#      You should have received a copy of the GNU General Public License
#      along with this program.  If not, see <https://www.gnu.org/licenses/>.

from typing import List, Tuple

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QFont
from PySide6.QtWidgets import QSizePolicy, QWidget


class WpmGraphWidget(QWidget):
    """A lightweight, dependency-free line chart that plots WPM over time.

    Draws a single line: the instantaneous WPM at each sample point, in the
    theme's primary color. Drawn with QPainter so no chart library is required.
    The widget is placed in the .ui file so its size/position can be edited in
    Qt Designer; the drawing logic lives here in src.
    """

    def __init__(self, parent: QWidget = None) -> None:
        super().__init__(parent)
        self._samples: List[Tuple[float, float]] = []
        self._primary: QColor = QColor("#808080")
        self._text_color: QColor = QColor("#aaaaaa")
        self._grid_color: QColor = QColor("#555555")
        self._window_color: QColor = QColor("#000000")
        self._hover_index: int = -1
        self.setMinimumHeight(60)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)

    def set_data(
        self,
        samples: List[Tuple[float, float]],
        primary: str = "#808080",
        text_color: str = "#aaaaaa",
        window_color: str = "#000000",
    ) -> None:
        """Set the (elapsed_seconds, wpm) samples and line color, then repaint."""
        self._samples = list(samples)
        self._primary = QColor(primary)
        self._text_color = QColor(text_color)
        self._window_color = QColor(window_color)
        self.update()

    def set_colors(
        self,
        primary: str,
        window_color: str = "#000000",
    ) -> None:
        """Update the line color without changing the data (theme changes)."""
        self._primary = QColor(primary)
        self._window_color = QColor(window_color)
        self.update()

    def clear(self) -> None:
        self._samples = []
        self.update()

    def sizeHint(self):
        return self.minimumSizeHint()

    def minimumSizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(0, 60)

    def _plot_rect(self) -> "QRect":
        from PySide6.QtCore import QRect
        rect = self.rect()
        return rect.adjusted(34, 8, -8, -16)

    def _index_at_x(self, x: float) -> int:
        """Return the index of the sample nearest to the given widget X."""
        if not self._samples:
            return -1
        plot = self._plot_rect()
        if plot.width() <= 0:
            return 0
        times = [s[0] for s in self._samples]
        t_max = times[-1]
        if t_max < 0.001:
            return 0
        frac = (x - plot.left()) / plot.width()
        return self._nearest_index(times, frac * t_max)

    @staticmethod
    def _nearest_index(times, t: float) -> int:
        """Return the index of the time closest to t."""
        best = 0
        best_dist = abs(times[0] - t)
        for i, tv in enumerate(times):
            d = abs(tv - t)
            if d < best_dist:
                best_dist = d
                best = i
        return best

    def mouseMoveEvent(self, event) -> None:
        idx = self._index_at_x(event.position().x())
        if idx != self._hover_index:
            self._hover_index = idx
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_index = -1
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        if rect.width() < 20 or rect.height() < 20:
            return
        plot = self._plot_rect()
        if not self._samples:
            self._draw_empty(painter, rect)
            return
        self._draw_chart(painter, plot)

    def _draw_empty(self, painter: QPainter, rect) -> None:
        """Draw the placeholder shown before any samples exist."""
        painter.setPen(QPen(self._text_color, 1))
        painter.drawText(rect, Qt.AlignCenter, "No WPM data")

    def _draw_chart(self, painter: QPainter, plot) -> None:
        """Draw grid, axes, line, points and hover readout."""
        times = [s[0] for s in self._samples]
        wpm = [s[1] for s in self._samples]
        t_min, t_max, w_min, w_max = self._scales(times, wpm)
        to_x = lambda t: plot.left() + (t - t_min) / (t_max - t_min) * plot.width()
        to_y = lambda w: plot.bottom() - (w - w_min) / (w_max - w_min) * plot.height()
        font = self._axis_font()
        self._draw_grid(painter, plot, w_min, w_max, font)
        self._draw_axis_labels(painter, plot, t_min, t_max)
        self._draw_line(painter, plot, [0.0] + times, [wpm[0]] + wpm, to_x, to_y)
        self._draw_points(painter, to_x, to_y)
        self._draw_hover(painter, plot, font, times, wpm, to_x, to_y)

    @staticmethod
    def _scales(times, wpm):
        """Return padded (t_min, t_max, w_min, w_max) axis bounds."""
        t_min, t_max = 0.0, times[-1]
        w_min, w_max = min(wpm), max(wpm)
        if t_max - t_min < 0.001:
            t_max = t_min + 1.0
        if w_max - w_min < 0.001:
            w_max = w_min + 1.0
        return t_min, t_max, w_min, max(w_max, 1.0)

    def _axis_font(self) -> QFont:
        """Return the smaller font used for axis labels."""
        font = QFont(self.font())
        font.setPointSizeF(max(6.0, font.pointSizeF() - 2))
        return font

    def _draw_grid(self, painter, plot, w_min, w_max, font) -> None:
        """Draw the horizontal grid lines and their WPM labels."""
        painter.setFont(font)
        painter.setPen(QPen(self._grid_color, 1, Qt.PenStyle.DotLine))
        for i in range(5):
            frac = i / 4.0
            gy = plot.top() + frac * plot.height()
            painter.drawLine(QPointF(plot.left(), gy), QPointF(plot.right(), gy))
            w_val = w_max - frac * (w_max - w_min)
            painter.setPen(QPen(self._text_color, 1))
            painter.drawText(QPointF(plot.left() - 4, gy + 3), f"{w_val:.0f}")
            painter.setPen(QPen(self._grid_color, 1, Qt.PenStyle.DotLine))

    def _draw_axis_labels(self, painter, plot, t_min, t_max) -> None:
        """Draw the start and end time labels and the plot border."""
        painter.setPen(QPen(self._text_color, 1))
        painter.drawText(QPointF(plot.left(), plot.bottom() + 12), f"{t_min:.0f}s")
        painter.drawText(QPointF(plot.right() - 20, plot.bottom() + 12), f"{t_max:.0f}s")
        painter.setPen(QPen(self._grid_color, 1))
        painter.drawRect(plot)

    def _draw_line(self, painter, plot, disp_times, disp_wpm, to_x, to_y) -> None:
        """Draw the filled WPM line starting from the origin."""
        path = QPainterPath()
        path.moveTo(to_x(disp_times[0]), to_y(disp_wpm[0]))
        for t, w in zip(disp_times[1:], disp_wpm[1:]):
            path.lineTo(to_x(t), to_y(w))
        fill = QPainterPath(path)
        fill.lineTo(to_x(disp_times[-1]), plot.bottom())
        fill.lineTo(to_x(disp_times[0]), plot.bottom())
        fill.closeSubpath()
        fill_color = QColor(self._primary)
        fill_color.setAlpha(50)
        painter.fillPath(fill, fill_color)
        painter.setPen(QPen(self._primary, 2))
        painter.drawPath(path)

    def _draw_points(self, painter, to_x, to_y) -> None:
        """Draw a dot at every sample."""
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._primary)
        for t, w in self._samples:
            painter.drawEllipse(QPointF(to_x(t), to_y(w)), 2.0, 2.0)

    def _draw_hover(self, painter, plot, font, times, wpm, to_x, to_y) -> None:
        """Draw the hover guide, highlighted point and WPM readout."""
        if not 0 <= self._hover_index < len(self._samples):
            return
        hx = to_x(times[self._hover_index])
        hy = to_y(wpm[self._hover_index])
        painter.setPen(QPen(self._text_color, 1, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(hx, plot.top()), QPointF(hx, plot.bottom()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._primary)
        painter.drawEllipse(QPointF(hx, hy), 3.5, 3.5)
        self._draw_readout(painter, plot, font, wpm[self._hover_index])

    def _draw_readout(self, painter, plot, font, wpm_value) -> None:
        """Draw the WPM readout box inside the plot area."""
        label = f"WPM: {wpm_value:.0f}"
        painter.setFont(font)
        fm = painter.fontMetrics()
        box = QRectF(plot.left() + 2, plot.top() + 2,
                     fm.horizontalAdvance(label) + 12, fm.height() + 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._window_color)
        painter.drawRoundedRect(box, 3, 3)
        painter.setPen(QPen(self._primary, 1))
        painter.drawText(box.adjusted(4, 2, -4, -2),
                         Qt.AlignLeft | Qt.AlignVCenter, label)
