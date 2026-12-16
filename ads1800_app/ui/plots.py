"""Time-based display buffers and independent Qt channel plots."""
from collections import deque
import math

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QCheckBox, QDoubleSpinBox, QGridLayout, QHBoxLayout,
                            QLabel, QMdiArea, QMdiSubWindow, QToolTip, QVBoxLayout, QWidget)

COLORS = ('#2563eb', '#dc2626', '#16a34a', '#9333ea', '#ea580c', '#0891b2', '#4f46e5', '#be123c')


class DisplayBuffer:
    def __init__(self, seconds=10):
        self.seconds = seconds
        self.blocks = deque()

    def append(self, times, values):
        if len(times):
            self.blocks.append((np.asarray(times, dtype=float), np.asarray(values, dtype=float)))
            self.trim()

    def trim(self):
        if not self.blocks:
            return
        cutoff = self.blocks[-1][0][-1] - self.seconds
        while self.blocks and self.blocks[0][0][-1] < cutoff:
            self.blocks.popleft()
        times, values = self.blocks[0]
        start = np.searchsorted(times, cutoff)
        if start:
            self.blocks[0] = (times[start:].copy(), values[:, start:].copy())

    def snapshot(self):
        if not self.blocks:
            return np.array([]), np.empty((0, 0))
        return (np.concatenate([b[0] for b in self.blocks]),
                np.concatenate([b[1] for b in self.blocks], axis=1))


def envelope_indices(values, width):
    """Retain both extrema in each pixel bucket, including narrow peaks."""
    size = len(values)
    if size <= width * 2:
        return np.arange(size)
    step = math.ceil(size / width)
    padded = np.full(math.ceil(size / step) * step, np.nan)
    padded[:size] = values
    bins = padded.reshape(-1, step)
    valid = np.isfinite(bins)
    offsets = np.arange(len(bins)) * step
    low = np.argmin(np.where(valid, bins, np.inf), axis=1) + offsets
    high = np.argmax(np.where(valid, bins, -np.inf), axis=1) + offsets
    # A nonfinite point splits the curve rather than connecting missing data.
    gaps = np.argmax(~valid, axis=1) + offsets
    gaps = gaps[(~valid).any(axis=1)]
    indices = np.unique(np.concatenate(([0, size - 1], low, high, gaps)))
    return indices[indices < size]


def nice_ticks(low, high, count=5):
    """Round tick values (1, 2, 2.5 or 5 × 10^k steps) inside [low, high].

    Picks the round step whose number of ticks is closest to ``count``
    without exceeding ``count`` + 1.
    """
    if not (np.isfinite(low) and np.isfinite(high)) or high <= low:
        return [low]
    power = math.floor(math.log10((high-low)/max(1, count-1)))
    best = None
    for exponent in (power-1, power, power+1):
        for mantissa in (1, 2, 2.5, 5):
            step = mantissa*10**exponent
            first = math.ceil(low/step-1e-9)
            last = math.floor(high/step+1e-9)
            n = last-first+1
            if 2 <= n <= count+1 and (best is None or abs(n-count) < abs(best[0]-count)):
                best = (n, step, first)
    if best is None:
        return [low, high]
    n, step, first = best
    return [0. if abs(i) < 1e-12 else round(i*step, 12) for i in range(first, first+n)]


def link_zoom(*canvases):
    """Canvases sharing an x axis follow each other's horizontal zoom."""
    for canvas in canvases:
        others = [c for c in canvases if c is not canvas]
        canvas.zoom_listeners.append(lambda zoom, others=others: [c.set_zoom(zoom, notify=False) for c in others])


def log_ticks(low, high, max_count):
    """Positions (log10 values) of 1-2-5 per decade between low and high, thinned to fit."""
    ticks = [math.log10(m)+e for e in range(math.floor(low), math.ceil(high)+1) for m in (1, 2, 5)
             if low-1e-9 <= math.log10(m)+e <= high+1e-9]
    if len(ticks) > max_count:
        ticks = [t for t in ticks if abs(t-round(t)) < 1e-9]
        while len(ticks) > max_count:
            ticks = ticks[::2]
    return ticks


class ChannelCanvas(QWidget):
    def __init__(self, color, parent=None):
        super().__init__(parent)
        self.color = color
        self.setMinimumSize(300, 180)
        self.times = np.array([])
        self.values = np.array([])
        self.x_range = (0, 10)
        self.y_range = (-1, 1)
        self.x_label = 'Tempo [s]'
        self.frequency_markers = []
        self.wrap_period = None  # e.g. 360 for principal phase in degrees
        self.log_x = False  # logarithmic horizontal axis (positive x only)
        self.overlays = []  # extra curves on the same x: [(values, color)], drawn beneath the main one
        self.overlays_above = False  # draw overlays over the main curve instead
        self.y_log_labels = False  # values are log10: ticks per decade, labels and readout as 10**value
        # Zoom: wheel = horizontal, Shift+wheel = vertical, right-drag = box,
        # left-drag = pan, double click = restore. Owners keep assigning the full
        # x_range/y_range; the properties return the zoomed view. Zoom is kept
        # per zoom_context (e.g. live stream vs saved hit) and across new data.
        self.zoomable_x = True
        self.zoom_context = None
        self.zoom_listeners = []  # called with the horizontal zoom (or None) after a user zoom
        self.view_listeners = []  # called (no arguments) after any zoom change
        self._drag = None
        self._rubber = None
        self.empty_message = 'Aguardando amostras...'
        self.setMouseTracking(True)

    def plot_rect(self):
        height = self.fontMetrics().height()
        return QRectF(85, 12, max(1, self.width()-105),
                      max(1, self.height()-12-(2*height+20)))

    def _log_active(self):
        return bool(self.log_x and self.x_range[0] > 0 and self.x_range[1] > self.x_range[0])

    def x_to_px(self, value, rect=None):
        rect = rect or self.plot_rect()
        x0, x1 = self.x_range
        if self._log_active():
            value = max(float(value), x0*1e-6)
            return rect.left()+(math.log10(value)-math.log10(x0))/(math.log10(x1)-math.log10(x0))*rect.width()
        return rect.left()+(value-x0)/(x1-x0)*rect.width()

    def px_to_x(self, pixel, rect=None):
        rect = rect or self.plot_rect()
        x0, x1 = self.x_range
        fraction = (pixel-rect.left())/rect.width()
        if self._log_active():
            return 10**(math.log10(x0)+fraction*(math.log10(x1)-math.log10(x0)))
        return x0+fraction*(x1-x0)

    def x_ticks(self, rect):
        """Tick values and labels: linear intervals, or 1-2-5 per decade on a log axis."""
        x0, x1 = self.x_range
        if self._log_active():
            ticks = []
            for exponent in range(math.floor(math.log10(x0)), math.ceil(math.log10(x1))+1):
                for mantissa in (1, 2, 5):
                    value = mantissa*10**exponent
                    if x0*(1-1e-9) <= value <= x1*(1+1e-9):
                        ticks.append(value)
            width = max([self.fontMetrics().horizontalAdvance(f'{v:g}') for v in ticks] or [10])+12
            if len(ticks)*width > rect.width():
                ticks = [v for v in ticks if f'{v:g}'.lstrip('0.').startswith('1')] or ticks[:1]
            return ticks
        label_width = max(self.fontMetrics().horizontalAdvance(f'{v:.6g}') for v in np.linspace(x0, x1, 5))+16
        intervals = max(1, min(6, int(rect.width()/label_width)))
        return nice_ticks(x0, x1, intervals+1)

    def y_ticks(self, rect):
        y0, y1 = self.y_range
        count = max(2, min(6, int(rect.height()/(self.fontMetrics().height()+10))))
        if self.y_log_labels:
            return log_ticks(y0, y1, count) or nice_ticks(y0, y1, count)
        if self.wrap_period == 360 and (y0, y1) == (-180, 180):
            return [-180, -90, 0, 90, 180]
        return nice_ticks(y0, y1, count)

    def y_text(self, value):
        return f'{10**value:.3g}' if self.y_log_labels else f'{value:.4g}'

    # Zoom -----------------------------------------------------------------
    @property
    def x_range(self):
        base = self.__dict__.get('_base_x', (0, 1))
        zoom = self._zoom().get('x')
        if zoom is None or not (base[1] > base[0]):
            return base
        a, b = zoom
        width = b-a
        if width >= (base[1]-base[0])*(1-1e-9):
            return base
        a = min(max(a, base[0]), base[1]-width)
        return (a, a+width)

    @x_range.setter
    def x_range(self, value):
        self._base_x = tuple(value)

    @property
    def y_range(self):
        base = self.__dict__.get('_base_y', (-1, 1))
        zoom = self._zoom()
        if zoom.get('y') is not None:
            return zoom['y']
        if zoom.get('x') is None or self.x_range == self.__dict__.get('_base_x'):
            return base
        return self._visible_y_range(base)

    @y_range.setter
    def y_range(self, value):
        self._base_y = tuple(value)

    def _zoom(self):
        return self.__dict__.setdefault('_zooms', {}).setdefault(self.__dict__.get('zoom_context'), {})

    def _visible_y_range(self, base):
        """With only a horizontal zoom, the vertical scale follows what is visible."""
        a, b = self.x_range
        key = (a, b, id(self.times), id(self.values), len(self.values), tuple(id(v) for v, _ in self.overlays), base)
        cache = self.__dict__.get('_y_cache')
        if cache and cache[0] == key:
            return cache[1]
        times = np.asarray(self.times)
        result = base
        if len(times) and len(times) == len(self.values):
            visible = (times >= a) & (times <= b)
            curves = [np.asarray(self.values, float)]+[np.asarray(v, float) for v, _ in self.overlays if len(v) == len(times)]
            values = np.concatenate([c[visible] for c in curves])
            values = values[np.isfinite(values)]
            if len(values):
                low, high = float(values.min()), float(values.max())
                margin = max((high-low)*.08, abs(high)*.05, 1e-12)
                result = (low-margin, high+margin)
        self._y_cache = (key, result)
        return result

    @property
    def zoom_range(self):
        """Current horizontal zoom (None = whole range)."""
        return self._zoom().get('x')

    @property
    def full_x_range(self):
        return self.__dict__.get('_base_x')

    def set_full_view(self, x_range, y_range):
        self.x_range, self.y_range = x_range, y_range

    def zoomed(self):
        zoom = self._zoom()
        return zoom.get('x') is not None or zoom.get('y') is not None

    def set_zoom(self, zoom_range, notify=True):
        """Horizontal zoom in data units (None restores the whole range)."""
        zoom = self._zoom()
        base = self.__dict__.get('_base_x', (0, 1))
        if zoom_range is not None and zoom_range[1]-zoom_range[0] >= (base[1]-base[0])*(1-1e-9):
            zoom_range = None
        zoom['x'] = None if zoom_range is None else (float(zoom_range[0]), float(zoom_range[1]))
        if zoom['x'] is not None:
            zoom['x'] = self.x_range  # store clamped
        self.update()
        if notify:
            for listener in self.zoom_listeners:
                listener(zoom['x'])
        for listener in self.view_listeners:
            listener()

    def set_y_zoom(self, zoom_range):
        self._zoom()['y'] = None if zoom_range is None else (float(min(zoom_range)), float(max(zoom_range)))
        self.update()
        for listener in self.view_listeners:
            listener()

    def reset_zoom(self):
        self._zoom()['y'] = None
        self.set_zoom(None)

    def py_to_y(self, pixel, rect=None):
        rect = rect or self.plot_rect()
        y0, y1 = self.y_range
        return y0+(rect.bottom()-pixel)/rect.height()*(y1-y0)

    def _zoom_axis(self, a, b, center, factor, logarithmic):
        if logarithmic and a > 0 and b > 0 and center > 0:
            la, lb, lc = math.log10(a), math.log10(b), math.log10(center)
            na = lc-(lc-la)*factor
            return 10**na, 10**(na+(lb-la)*factor)
        start = center-(center-a)*factor
        return start, start+(b-a)*factor

    def wheelEvent(self, event):
        if not self.zoomable_x or not len(self.times):
            return super().wheelEvent(event)
        steps = event.angleDelta().y()/120
        if not steps:
            return
        rect = self.plot_rect()
        factor = .8**steps
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            y0, y1 = self.y_range
            center = self.py_to_y(min(max(event.position().y(), rect.top()), rect.bottom()), rect)
            self.set_y_zoom(self._zoom_axis(y0, y1, center, factor, False))
            event.accept()
            return
        a, b = self.x_range
        center = self.px_to_x(min(max(event.position().x(), rect.left()), rect.right()), rect)
        times = np.asarray(self.times)
        minimum = 5*float(np.median(np.diff(times))) if len(times) > 1 else 1e-12
        new = self._zoom_axis(a, b, center, factor, self._log_active())
        if new[1]-new[0] < minimum:
            return
        self.set_zoom(new)
        event.accept()

    def mousePressEvent(self, event):
        if self.zoomable_x and event.button() == Qt.MouseButton.RightButton:
            self._rubber = (event.position(), event.position())
        elif self.zoomable_x and self.zoomed() and event.button() == Qt.MouseButton.LeftButton:
            zoom = self._zoom()
            self._drag = (event.position(), self.x_range if zoom.get('x') else None, zoom.get('y'))
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag = None
        if self._rubber is not None:
            (start, end), self._rubber = self._rubber, None
            rect = self.plot_rect()
            # Convert both corners before zooming: an x zoom alone rescales y.
            xs = sorted((self.px_to_x(start.x(), rect), self.px_to_x(end.x(), rect)))
            ys = (self.py_to_y(start.y(), rect), self.py_to_y(end.y(), rect))
            if abs(end.y()-start.y()) > 6:
                self.set_y_zoom(ys)
            if abs(end.x()-start.x()) > 6:
                self.set_zoom(xs)
            self.update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.zoomable_x:
            self.reset_zoom()
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if self._rubber is not None:
            self._rubber = (self._rubber[0], event.position())
            self.update()
            return
        if self._drag is not None:
            start, x_zoom, y_zoom = self._drag
            rect = self.plot_rect()
            if x_zoom is not None:
                a, b = x_zoom
                if self._log_active() and a > 0:
                    shift = (event.position().x()-start.x())/rect.width()*(math.log10(b)-math.log10(a))
                    self.set_zoom((10**(math.log10(a)-shift), 10**(math.log10(b)-shift)))
                else:
                    shift = (event.position().x()-start.x())/rect.width()*(b-a)
                    self.set_zoom((a-shift, b-shift))
            if y_zoom is not None:
                shift = (event.position().y()-start.y())/rect.height()*(y_zoom[1]-y_zoom[0])
                self.set_y_zoom((y_zoom[0]+shift, y_zoom[1]+shift))
            return
        rect = self.plot_rect()
        if rect.contains(event.position()) and len(self.times):
            x = self.px_to_x(event.position().x(), rect)
            index = int(np.argmin(abs(self.times-x)))
            unit = 'Hz' if self.x_label == 'Frequência [Hz]' else 's'
            QToolTip.showText(event.globalPosition().toPoint(),
                             f'{self.times[index]:.6g} {unit}\nValor: '
                             f'{(10**self.values[index] if self.y_log_labels else self.values[index]):.6g}', self)
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def paint_rubber(self, painter):
        if self._rubber is None:
            return
        start, end = self._rubber
        painter.setPen(QPen(QColor('#2563eb'), 1, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(37, 99, 235, 30))
        painter.drawRect(QRectF(start, end).normalized())

    def paint_frequency_markers(self, painter):
        rect = self.plot_rect()
        x0, x1 = self.x_range
        if self.x_label != 'Frequência [Hz]' or x1 <= x0:
            return
        painter.save()
        painter.setClipRect(rect)
        painter.setPen(QPen(QColor('#9333ea'), 1, Qt.PenStyle.DashLine))
        previous_right = [-float('inf')]*2
        for frequency in sorted(self.frequency_markers):
            if not x0 <= frequency <= x1:
                continue
            x = self.x_to_px(frequency, rect)
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            label = f'{frequency:.3g} Hz'
            width = self.fontMetrics().horizontalAdvance(label)+8
            left = max(rect.left(), min(x+3, rect.right()-width))
            for lane in range(2):
                if left > previous_right[lane]+4:
                    box = QRectF(left, rect.top()+lane*(self.fontMetrics().height()+4), width, self.fontMetrics().height()+4)
                    painter.fillRect(box, QColor(255, 255, 255, 220))
                    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
                    previous_right[lane] = left+width
                    break
        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('white'))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.plot_rect()
        left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
        text_height = self.fontMetrics().height()+4
        x0, x1 = self.x_range
        y0, y1 = self.y_range
        for value in (self.y_ticks(rect) if y1 > y0 else []):
            y = bottom - (value - y0) / (y1 - y0) * rect.height()
            painter.setPen(QColor('#e2e8f0'))
            painter.drawLine(QPointF(left, y), QPointF(right, y))
            painter.setPen(QColor('#475569'))
            painter.drawText(QRectF(0, y - 9, left - 8, 18), Qt.AlignmentFlag.AlignRight, self.y_text(value))
        # Reserve space from actual font metrics; endpoint labels stay inside the widget.
        logarithmic = self._log_active()
        ticks = self.x_ticks(rect)
        label_width = max(self.fontMetrics().horizontalAdvance(f'{v:.6g}') for v in ticks)+16
        for value in ticks:
            x = self.x_to_px(value, rect)
            painter.setPen(QColor('#e2e8f0'))
            painter.drawLine(QPointF(x, top), QPointF(x, bottom))
            painter.setPen(QColor('#334155'))
            label_left = max(0, min(x-label_width/2, self.width()-label_width))
            painter.drawText(QRectF(label_left, bottom+4, label_width, text_height),
                             Qt.AlignmentFlag.AlignCenter, f'{value:.6g}')
        painter.drawText(QRectF(left, bottom+text_height+5, rect.width(), text_height),
                         Qt.AlignmentFlag.AlignCenter, self.x_label+(' · escala log' if logarithmic else ''))
        if not len(self.times):
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.empty_message)
            return
        painter.save()
        painter.setClipRect(rect)
        self.paint_signal_region(painter)
        painter.restore()
        painter.setClipRect(rect)
        overlays = [(np.asarray(v, float), color) for v, color in self.overlays if len(v) == len(self.times)]
        if not self.overlays_above:
            for values, color in overlays:
                self.paint_curve(painter, rect, values, color)
        self.paint_curve(painter, rect, self.values, self.color)
        if self.overlays_above:
            for values, color in overlays:
                self.paint_curve(painter, rect, values, color, width=1.2)
        self.paint_frequency_markers(painter)
        self.paint_rubber(painter)

    def paint_curve(self, painter, rect, values, color, style=Qt.PenStyle.SolidLine, width=1.4):
        logarithmic = self._log_active()
        y0, y1 = self.y_range
        bottom = rect.bottom()
        painter.setPen(QPen(QColor(color), width, style))
        points = QPolygonF()
        previous = None
        # Only the visible samples are reduced to the pixel envelope, so a deep
        # zoom keeps every sample instead of a coarse full-record envelope.
        times = np.asarray(self.times)
        lo, hi = 0, len(values)
        if len(times) == len(values) and len(times) > 2 and times[-1] >= times[0]:
            lo = max(0, int(np.searchsorted(times, self.x_range[0]))-1)
            hi = min(len(values), int(np.searchsorted(times, self.x_range[1], side='right'))+1)
        for i in lo+envelope_indices(values[lo:hi], max(1, int(rect.width()))):
            if logarithmic and self.times[i] <= 0:
                continue  # zero frequency has no position on a log axis
            # A wrapped phase (±180°) splits the curve instead of a vertical segment.
            if not np.isfinite(values[i]) or (self.wrap_period and previous is not None
                                              and abs(values[i]-previous) > self.wrap_period/2):
                painter.drawPolyline(points)
                points = QPolygonF()
                previous = None
                if not np.isfinite(values[i]):
                    continue
            previous = values[i]
            points.append(QPointF(self.x_to_px(self.times[i], rect),
                                  bottom - (values[i] - y0) / (y1 - y0) * rect.height()))
        painter.drawPolyline(points)

    def paint_signal_region(self, painter):
        """Optional acquisition-window background, beneath the signal trace."""
        pass


class ChannelPlot(QWidget):
    limits_changed = pyqtSignal(float, float, bool)

    def __init__(self, label, unit, color):
        super().__init__()
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        title = QLabel(f'{label} [{unit}]' if unit else label)
        title.setStyleSheet(f'font-weight: bold; color: {color}')
        header.addWidget(title)
        header.addStretch()
        self.auto = QCheckBox('Y automático')
        self.auto.setChecked(True)
        header.addWidget(self.auto)
        layout.addLayout(header)
        self.unit = unit
        self.current_value = QLabel('—')
        self.current_value.setTextFormat(Qt.TextFormat.PlainText)
        self.current_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.current_value.setWordWrap(True)
        self.current_value.setStyleSheet(f'font-size: 22px; font-weight: bold; color: {color}')
        self.current_value.setToolTip('Valor da última amostra recebida, já calibrado. Não é média, RMS ou pico.')
        self.value_time = QLabel('Aguardando amostras')
        layout.addWidget(self.current_value)
        layout.addWidget(self.value_time)
        scale = QHBoxLayout()
        self.minimum, self.maximum = QDoubleSpinBox(), QDoubleSpinBox()
        for name, field, value in [('Mín.', self.minimum, -1), ('Máx.', self.maximum, 1)]:
            field.setRange(-1e12, 1e12)
            field.setDecimals(6)
            field.setValue(value)
            field.setEnabled(False)
            scale.addWidget(QLabel(name))
            scale.addWidget(field)
            field.valueChanged.connect(self._limits_edited)
        layout.addLayout(scale)
        self.canvas = ChannelCanvas(color)
        layout.addWidget(self.canvas, 1)
        self.message = QLabel('Tempo desde o início (s)')
        layout.addWidget(self.message)
        self.auto.toggled.connect(self._toggle_auto)

    def _toggle_auto(self, automatic):
        self.minimum.setEnabled(not automatic)
        self.maximum.setEnabled(not automatic)
        self._limits_edited()

    def _limits_edited(self):
        self.refresh()
        if self.minimum.value() < self.maximum.value():
            self.limits_changed.emit(self.minimum.value(), self.maximum.value(), self.auto.isChecked())

    def set_limits(self, minimum, maximum, automatic):
        for widget in (self.minimum, self.maximum, self.auto):
            widget.blockSignals(True)
        self.minimum.setValue(minimum)
        self.maximum.setValue(maximum)
        self.auto.setChecked(automatic)
        self.minimum.setEnabled(not automatic)
        self.maximum.setEnabled(not automatic)
        for widget in (self.minimum, self.maximum, self.auto):
            widget.blockSignals(False)
        self.refresh()

    def refresh(self):
        if len(self.canvas.values) and len(self.canvas.times):
            value = float(self.canvas.values[-1])
            suffix = f' {self.unit}' if self.unit else ''
            number = f'{value:.6g}'.replace('.', ',') if math.isfinite(value) else 'Inválido'
            self.current_value.setText(number + suffix)
            self.value_time.setText(f'Última amostra · t = {self.canvas.times[-1]:.3f} s'.replace('.', ','))
        else:
            self.current_value.setText('—')
            self.value_time.setText('Aguardando amostras')
        if self.auto.isChecked():
            finite = self.canvas.values[np.isfinite(self.canvas.values)]
            if len(finite):
                low, high = float(finite.min()), float(finite.max())
                margin = max((high - low) * .05, abs(low) * .01, 1e-6)
                self.canvas.y_range = (low - margin, high + margin)
            self.message.setText('Tempo desde o início (s)')
        elif self.minimum.value() < self.maximum.value():
            self.canvas.y_range = (self.minimum.value(), self.maximum.value())
            self.message.setText('Tempo desde o início (s)')
        else:
            self.message.setText('O mínimo deve ser menor que o máximo. Escala anterior mantida.')
        self.canvas.update()


class PlotWindow(QMdiSubWindow):
    hidden_by_user = pyqtSignal()

    def closeEvent(self, event):
        # Closing a plot only hides it; the checkbox can restore it and its data.
        event.ignore()
        self.hidden_by_user.emit()


class PlotDashboard(QMdiArea):
    limits_changed = pyqtSignal(int, float, float, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setOption(QMdiArea.AreaOption.DontMaximizeSubWindowOnActivation, True)
        self.windows = []
        self.buffer = DisplayBuffer()
        self.panels = []
        self.origin = None
        self.dirty = False
        self.columns = 2
        self.channel_controls = QWidget()
        self.channel_layout = QGridLayout(self.channel_controls)
        self.channel_layout.setContentsMargins(0, 0, 0, 0)
        self.channel_checks = []
        self.channel_numbers = []
        self.visibility = {}
        self.live_status = QLabel('Aguardando amostras.')
        self.placeholder = QLabel('Inicie a aquisição para visualizar os canais selecionados.', self.viewport())
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setWordWrap(True)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.set_refresh_rate(10)

    def reset(self, channels):
        for window in self.windows:
            self.removeSubWindow(window)
            window.hide()
            window.deleteLater()
        self.windows = []
        self.panels = []
        for check in self.channel_checks:
            self.channel_layout.removeWidget(check)
            check.deleteLater()
        self.channel_checks = []
        self.channel_numbers = []
        self.placeholder.hide()
        self.live_status.setText('Aguardando amostras.')
        self.buffer.blocks.clear()
        self.origin = None
        for i, channel in enumerate(channels):
            panel = ChannelPlot(channel.label(), channel.unit, COLORS[i % len(COLORS)])
            panel.set_limits(channel.display_min, channel.display_max, channel.display_auto)
            panel.limits_changed.connect(lambda low, high, auto, number=channel.number: self.limits_changed.emit(number, low, high, auto))
            self.panels.append(panel)
            window = PlotWindow()
            window.setWidget(panel)
            window.setWindowTitle(f'CH {channel.number + 1} · {channel.label()}')
            window.setMinimumSize(380, 350)
            self.addSubWindow(window)
            window.hidden_by_user.connect(lambda index=i: self.set_channel_visible(index, False))
            self.windows.append(window)
            self.channel_numbers.append(channel.number)
            check = QCheckBox(f'CH {channel.number + 1} · {channel.label()}')
            check.setToolTip('Mostrar/ocultar apenas o gráfico. A aquisição e o CSV continuam para este canal.')
            check.setChecked(self.visibility.get(channel.number, True))
            self.channel_checks.append(check)
            self.channel_layout.addWidget(check, i // 4, i % 4)
            check.toggled.connect(lambda visible, index=i: self.set_channel_visible(index, visible))
        self.set_columns(self.columns)
        self.dirty = True

    def set_channel_visible(self, index, visible):
        check = self.channel_checks[index]
        check.blockSignals(True)
        check.setChecked(visible)
        check.blockSignals(False)
        self.visibility[self.channel_numbers[index]] = visible
        self.set_columns(self.columns)
        self.dirty = True
        self.refresh()

    def set_columns(self, columns):
        self.columns = columns
        visible_windows = []
        for i, window in enumerate(self.windows):
            visible = self.channel_checks[i].isChecked()
            self.panels[i].setVisible(visible)
            window.setVisible(visible)
            if visible:
                visible_windows.append(window)
        self.placeholder.setVisible(not visible_windows)
        if self.panels and not visible_windows:
            self.placeholder.setText('Todos os gráficos estão ocultos. Marque um canal acima para visualizá-lo.')
        if not visible_windows:
            return
        columns = min(columns, len(visible_windows))
        rows = math.ceil(len(visible_windows) / columns)
        width = max(380, self.viewport().width() // columns)
        height = max(350, self.viewport().height() // rows)
        for i, window in enumerate(visible_windows):
            window.showNormal()
            window.setGeometry((i % columns) * width, (i // columns) * height, width, height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'placeholder'):
            self.placeholder.setGeometry(self.viewport().rect())

    def set_window(self, seconds):
        self.buffer.seconds = seconds
        self.buffer.trim()
        self.dirty = True
        self.refresh()

    def set_refresh_rate(self, hz):
        self.timer.start(round(1000 / hz))

    def append(self, timestamps, values):
        if len(timestamps):
            if self.origin is None:
                self.origin = timestamps[0]
            self.buffer.append(np.asarray(timestamps) - self.origin, values)
            self.dirty = True

    def refresh(self):
        if not self.dirty:
            return
        times, values = self.buffer.snapshot()
        # Follow the newest sample from the first packet, preserving the chosen span.
        end = float(times[-1]) if len(times) else 0
        if len(times):
            self.live_status.setText(f'Última amostra: {end:.3f} s · janela acompanha os dados recebidos')
        for i, panel in enumerate(self.panels):
            if not self.channel_checks[i].isChecked():
                continue
            panel.canvas.times = times
            panel.canvas.values = values[i] if len(values) > i else np.array([])
            panel.canvas.x_range = (end - self.buffer.seconds, end)
            panel.refresh()
        self.dirty = False
