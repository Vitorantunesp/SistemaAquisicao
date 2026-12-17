"""Animated mode shape: rotatable, zoomable 3D view of the impact grid."""
import math

import numpy as np
from PyQt6.QtCore import QPointF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QToolTip, QWidget
from scipy.spatial import Delaunay

# (azimuth, elevation) in degrees. Elevation 90 looks down the Z axis with
# X to the right and Y up, exactly like the geometry in the configuration.
VIEWS = {'Isométrica': (-35., 32.), 'Superior (XY)': (0., 90.), 'Frontal (XZ)': (0., 0.), 'Lateral (YZ)': (-90., 0.)}

POSITIVE = QColor('#2563eb')
NEGATIVE = QColor('#e87916')


def shape_color(value, peak, alpha=255):
    """Blue for +Z, orange for −Z, paler near zero."""
    strength = 0. if peak <= 0 else min(1., abs(value)/peak)
    base = POSITIVE if value >= 0 else NEGATIVE
    white = QColor('#f8fafc')
    mix = .25+.75*strength
    return QColor(round(white.red()+(base.red()-white.red())*mix), round(white.green()+(base.green()-white.green())*mix),
                  round(white.blue()+(base.blue()-white.blue())*mix), alpha)


class ModeView(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(400, 300)
        self.setMouseTracking(True)
        self.config = None
        self.shape = {}
        self.shape_imag = {}
        self.mode_label = 'Nenhum modo selecionado'
        self.phase = 0
        self.amplitude = .25
        self.speed = .5
        self.playing = True
        self.show_point_labels = False
        self.show_sensors = True
        self.show_sensor_labels = False
        self.show_mesh = True
        self.excluded = set()  # points left out of the post-processing
        self.reset_view(update=False)
        self._drag = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(40)

    # View state -----------------------------------------------------------
    def reset_view(self, update=True):
        self.azimuth, self.elevation = VIEWS['Isométrica']
        self.zoom = 1.
        self.pan = QPointF(0, 0)
        if update:
            self.update()

    def set_view(self, name):
        self.azimuth, self.elevation = VIEWS[name]
        self.zoom = 1.
        self.pan = QPointF(0, 0)
        self.update()

    def tick(self):
        if self.playing and self.isVisible() and self.shape:
            self.phase = (self.phase+2*np.pi*self.speed*.04) % (2*np.pi)
            self.update()

    # Geometry -------------------------------------------------------------
    def _frame(self):
        c = self.config
        xy = np.asarray([*c.outline, *[v[1:] for v in c.points], *[s['position'] for s in c.sensors]], float)
        center = (xy.min(axis=0)+xy.max(axis=0))/2
        span = max(float(np.ptp(xy, axis=0).max()), 1e-6)
        return center, span

    def rotate(self, x, y, z):
        """Model (relative, metres) → (screen x, screen y up, depth towards the viewer)."""
        a, e = math.radians(self.azimuth), math.radians(self.elevation)
        x1 = x*math.cos(a)-y*math.sin(a)
        y1 = x*math.sin(a)+y*math.cos(a)
        return x1, y1*math.sin(e)+z*math.cos(e), -y1*math.cos(e)+z*math.sin(e)

    def projector(self):
        center, span = self._frame()
        extent = span*(.75+self.amplitude)
        scale = .8*min(self.width(), self.height()-60)/max(extent, 1e-9)*self.zoom
        cx, cy = self.width()/2+self.pan.x(), self.height()/2+10+self.pan.y()

        def project(x, y, z=0.):
            sx, sy, depth = self.rotate(x-center[0], y-center[1], z)
            return QPointF(cx+scale*sx, cy-scale*sy), depth
        return project, span

    def displacement(self, name, span):
        return (self.shape.get(name, 0)*np.cos(self.phase)-self.shape_imag.get(name, 0)*np.sin(self.phase))*span*self.amplitude

    def deformed_points(self):
        """[(name, screen point, depth, value, measured)] of the impact points at the current phase."""
        project, span = self.projector()
        result = []
        for name, x, y in self.config.points:
            measured = name in self.shape
            value = self.displacement(name, span) if measured else 0.
            point, depth = project(x, y, value)
            result.append((name, point, depth, value, measured))
        return result

    # Drawing --------------------------------------------------------------
    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#f8fafc'))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.config is None:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Abra um ensaio e calcule os modos.')
            return
        c = self.config
        project, span = self.projector()
        # Undeformed reference plane.
        p.setBrush(QColor(226, 232, 240, 140))
        p.setPen(QPen(QColor('#94a3b8'), 1, Qt.PenStyle.DashLine))
        p.drawPolygon(QPolygonF([project(*v)[0] for v in c.outline]))
        points = self.deformed_points()
        peak = max([abs(self.shape.get(n, 0)) for n, *_ in points]+[1e-30])*span*self.amplitude
        measured = [(n, pt, d, v) for n, pt, d, v, m in points if m]
        if self.show_mesh and len(measured) >= 3:
            self.paint_mesh(p, measured, peak)
        # Undeformed position → deformed position, then the points, back to front.
        for name, point, depth, value, is_measured in sorted(points, key=lambda item: item[2]):
            x, y = next((px, py) for n, px, py in c.points if n == name)
            base = project(x, y)[0]
            if name in self.excluded:
                # Left out by the user: a light cross, no displacement.
                p.setPen(QPen(QColor('#94a3b8'), 1.5))
                p.drawLine(point+QPointF(-4, -4), point+QPointF(4, 4))
                p.drawLine(point+QPointF(-4, 4), point+QPointF(4, -4))
            elif is_measured:
                p.setPen(QPen(QColor('#94a3b8'), 1, Qt.PenStyle.DotLine))
                p.drawLine(base, point)
                p.setPen(QPen(QColor('#334155'), 1))
                p.setBrush(shape_color(value, peak))
                p.drawEllipse(point, 4.5, 4.5)
            else:
                p.setPen(QPen(QColor('#94a3b8'), 1))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(point, 4, 4)
            if self.show_point_labels:
                p.setPen(QColor('#475569'))
                p.drawText(point+QPointF(7, -7), name if is_measured else
                           f'{name} (excluído)' if name in self.excluded else f'{name} (sem estimativa)')
        if self.show_sensors:
            for sensor in c.sensors:
                a = project(*sensor['position'])[0]
                p.setPen(QPen(QColor('#16a34a'), 2))
                p.drawLine(a+QPointF(-4, -4), a+QPointF(4, 4))
                p.drawLine(a+QPointF(-4, 4), a+QPointF(4, -4))
                if self.show_sensor_labels:
                    p.drawText(a+QPointF(7, 14), sensor['name'])
        self.paint_axes(p)
        p.setPen(QColor('#334155'))
        p.drawText(12, 22, self.mode_label)
        p.setPen(QColor('#64748b'))
        p.drawText(12, self.height()-12, 'Arrastar: girar · roda: zoom · Shift+arrastar: deslocar · duplo clique: restaurar')

    def paint_mesh(self, p, measured, peak):
        """Delaunay surface over the measured points, faces coloured by mean displacement."""
        coordinates = {n: (x, y) for n, x, y in self.config.points}
        xy = np.asarray([coordinates[n] for n, *_ in measured], float)
        try:
            triangles = Delaunay(xy).simplices
        except Exception:
            return  # collinear or repeated points: no surface, points only
        faces = []
        for tri in triangles:
            corners = [measured[i] for i in tri]
            faces.append((np.mean([c[2] for c in corners]), [c[1] for c in corners], np.mean([c[3] for c in corners])))
        p.setPen(QPen(QColor(71, 85, 105, 90), .8))
        for _, corners, value in sorted(faces, key=lambda f: f[0]):
            p.setBrush(shape_color(value, peak, 170))
            p.drawPolygon(QPolygonF(corners))

    def paint_axes(self, p):
        origin = QPointF(42, self.height()-52)
        for label, vector, color in (('X', (1, 0, 0), '#dc2626'), ('Y', (0, 1, 0), '#16a34a'), ('Z', (0, 0, 1), '#2563eb')):
            sx, sy, _ = self.rotate(*vector)
            tip = origin+QPointF(22*sx, -22*sy)
            p.setPen(QPen(QColor(color), 2))
            p.drawLine(origin, tip)
            if math.hypot(sx, sy) > .15:
                p.drawText(tip+QPointF(3*np.sign(sx) if abs(sx) > .1 else -3, -3*np.sign(sy) if abs(sy) > .1 else 4), label)

    # Interaction ----------------------------------------------------------
    def wheelEvent(self, event):
        steps = event.angleDelta().y()/120
        if steps:
            self.zoom = float(np.clip(self.zoom*1.15**steps, .2, 20))
            self.update()
            event.accept()

    def mousePressEvent(self, event):
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            pan = event.button() == Qt.MouseButton.MiddleButton or event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            self._drag = ('pan' if pan else 'rotate', event.position(), self.azimuth, self.elevation, QPointF(self.pan))

    def mouseReleaseEvent(self, event):
        self._drag = None

    def mouseDoubleClickEvent(self, event):
        self.reset_view()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            kind, start, azimuth, elevation, pan = self._drag
            delta = event.position()-start
            if kind == 'rotate':
                self.azimuth = azimuth-.5*delta.x()
                self.elevation = float(np.clip(elevation+.5*delta.y(), -90, 90))
            else:
                self.pan = pan+delta
            self.update()
            return
        if self.config is None:
            return
        # Hover: name and relative displacement of the nearest point.
        best = None
        for name, point, _, _, is_measured in self.deformed_points():
            distance = math.hypot(point.x()-event.position().x(), point.y()-event.position().y())
            if distance < 10 and (best is None or distance < best[0]):
                best = (distance, name, is_measured)
        if best:
            _, name, is_measured = best
            text = (f"{name}: {self.shape[name]:+.3g} (real)" + (f", {self.shape_imag.get(name, 0):+.3g} (imag.)" if self.shape_imag else '')
                    if is_measured else f'{name}: excluído pelo usuário' if name in self.excluded else f'{name}: sem estimativa')
            QToolTip.showText(event.globalPosition().toPoint(), text, self)
        else:
            QToolTip.hideText()
