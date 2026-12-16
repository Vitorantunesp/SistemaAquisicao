"""MAC matrix of the identified modes: colour map, similar pairs and mode complexity."""
import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (QDoubleSpinBox, QHBoxLayout, QLabel, QToolTip, QVBoxLayout, QWidget)

from ads1800_app.modal_post import mac_matrix, mac_pairs, mode_complexity


def mac_color(value):
    """0 = white, 1 = dark blue."""
    if not np.isfinite(value):
        return QColor('#e5e7eb')
    v = float(np.clip(value, 0, 1))
    return QColor(round(255-(255-30)*v), round(255-(255-64)*v), round(255-(255-175)*v))


class MacCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 300)
        self.setMouseTracking(True)
        self.matrix = np.zeros((0, 0))
        self.labels = []
        self.threshold = .9

    def grid(self):
        n = len(self.matrix)
        side = max(10, min(self.width()-150, self.height()-90))
        cell = side/max(n, 1)
        return QRectF(95, 30, cell*n, cell*n), cell

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('white'))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = len(self.matrix)
        if not n:
            p.setPen(QColor('#64748b'))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Calcule os modos para ver a matriz MAC.')
            return
        rect, cell = self.grid()
        small = cell < 34
        for i in range(n):
            for j in range(n):
                value = self.matrix[i, j]
                box = QRectF(rect.left()+j*cell, rect.top()+i*cell, cell, cell)
                p.fillRect(box, mac_color(value))
                warn = i != j and np.isfinite(value) and value >= self.threshold
                p.setPen(QPen(QColor('#dc2626') if warn else QColor('#cbd5e1'), 2.5 if warn else .8))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(box)
                if not small:
                    p.setPen(QColor('white') if np.isfinite(value) and value > .55 else QColor('#0f172a'))
                    p.drawText(box, Qt.AlignmentFlag.AlignCenter, '—' if not np.isfinite(value) else f'{value:.2f}')
        p.setPen(QColor('#334155'))
        for i, label in enumerate(self.labels):
            p.drawText(QRectF(0, rect.top()+i*cell, rect.left()-6, cell), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)
            p.save()
            p.translate(rect.left()+(i+.5)*cell, rect.bottom()+6)
            p.rotate(35)
            p.drawText(QPointF(0, 10), label)
            p.restore()
        # Colour scale.
        bar = QRectF(rect.right()+18, rect.top(), 12, rect.height())
        for k in range(100):
            p.fillRect(QRectF(bar.left(), bar.bottom()-(k+1)*bar.height()/100, bar.width(), bar.height()/100+1), mac_color(k/99))
        p.setPen(QColor('#334155'))
        p.drawRect(bar)
        p.drawText(QPointF(bar.right()+4, bar.top()+10), '1')
        p.drawText(QPointF(bar.right()+4, bar.bottom()), '0')

    def mouseMoveEvent(self, event):
        n = len(self.matrix)
        if not n:
            return
        rect, cell = self.grid()
        position = event.position()
        if rect.contains(position):
            i, j = int((position.y()-rect.top())//cell), int((position.x()-rect.left())//cell)
            if 0 <= i < n and 0 <= j < n:
                QToolTip.showText(event.globalPosition().toPoint(),
                                  f'MAC({self.labels[i]}, {self.labels[j]}) = {self.matrix[i, j]:.4f}', self)
                return
        QToolTip.hideText()


class MacPage(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        intro = QLabel('MAC entre as formas modais identificadas: 1 = mesma forma, 0 = formas ortogonais. '
                       'A diagonal vale 1. Valores altos fora da diagonal indicam modos pouco distinguíveis '
                       'com os pontos medidos (malha espacial insuficiente, modo duplicado ou polo espúrio).')
        intro.setWordWrap(True)
        layout.addWidget(intro)
        row = QHBoxLayout()
        row.addWidget(QLabel('Destacar fora da diagonal a partir de'))
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(.05, 1)
        self.threshold.setSingleStep(.05)
        self.threshold.setDecimals(2)
        self.threshold.setValue(.9)
        self.threshold.valueChanged.connect(self.refresh_pairs)
        row.addWidget(self.threshold)
        row.addStretch()
        layout.addLayout(row)
        self.canvas = MacCanvas()
        layout.addWidget(self.canvas, 1)
        self.pairs = QLabel('')
        self.pairs.setWordWrap(True)
        layout.addWidget(self.pairs)
        self.complexity = QLabel('')
        self.complexity.setWordWrap(True)
        layout.addWidget(self.complexity)
        self.modes = []

    def set_modes(self, modes):
        self.modes = list(modes or [])
        self.canvas.matrix = mac_matrix(self.modes) if self.modes else np.zeros((0, 0))
        self.canvas.labels = [f"M{i+1} · {m['frequency_hz']:.4g} Hz" for i, m in enumerate(self.modes)]
        lines = []
        for i, mode in enumerate(self.modes, 1):
            c = mode_complexity(mode)
            if c['mpc'] is not None:
                lines.append(f"M{i}: MPC {c['mpc']:.3f}, MPD {c['mpd_deg']:.1f}°")
        self.complexity.setText('Complexidade (MPC = 1 e MPD = 0° para modo real): '+'; '.join(lines) if lines else '')
        self.refresh_pairs()

    def refresh_pairs(self, *_):
        self.canvas.threshold = self.threshold.value()
        self.canvas.update()
        if not self.modes:
            self.pairs.setText('')
            return
        pairs = mac_pairs(self.canvas.matrix, self.threshold.value())
        self.pairs.setText('Sem pares fora da diagonal acima do limite.' if not pairs else
                           'Pares semelhantes (contorno vermelho): ' +
                           '; '.join(f'M{i+1} × M{j+1} = {v:.3f}' for i, j, v in pairs))
        self.pairs.setStyleSheet('' if not pairs else 'color: #b91c1c;')
