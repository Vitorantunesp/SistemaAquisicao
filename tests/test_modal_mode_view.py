"""Mode shape view: orientation (Y up like the configuration), rotation, zoom, labels, mesh."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest

import numpy as np
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent, QWheelEvent
from PyQt6.QtWidgets import QApplication

from ads1800_app.modal import ModalConfig
from ads1800_app.ui.mode_view import ModeView, VIEWS


def view():
    points = [[f'P{i*4+j+1}', .1+.8*j/3, .1+.4*i/2] for i in range(3) for j in range(4)]
    v = ModeView()
    v.config = ModalConfig(points=points, outline=[[0, 0], [1, 0], [1, .6], [0, .6]], accelerometer=[.9, .5])
    v.resize(640, 440)
    v.playing = False
    v.shape = {n: float(np.sin(np.pi*x)) for n, x, y in points}
    return v


def mouse(widget, kind, position, button, modifiers=Qt.KeyboardModifier.NoModifier):
    point = QPointF(*position)
    buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    return QMouseEvent(kind, point, widget.mapToGlobal(point), button, buttons, modifiers)


class ModeViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def screen(self, v, name):
        return next(point for n, point, *_ in v.deformed_points() if n == name)

    def test_top_view_matches_configuration(self):
        v = view()
        v.amplitude = 0
        v.set_view('Superior (XY)')
        p1, p4, p9 = self.screen(v, 'P1'), self.screen(v, 'P4'), self.screen(v, 'P9')
        self.assertGreater(p4.x(), p1.x())  # +X to the right
        self.assertLess(p9.y(), p1.y())     # +Y up on screen (was mirrored before)
        self.assertAlmostEqual(p9.x(), p1.x(), places=6)

    def test_positive_shape_moves_up_in_front_view(self):
        v = view()
        v.set_view('Frontal (XZ)')
        v.amplitude = .3
        moved = self.screen(v, 'P2')
        v.amplitude = 0
        self.assertLess(moved.y(), self.screen(v, 'P2').y())  # +Z up

    def test_rotate_zoom_pan_reset(self):
        v = view()
        start = (v.azimuth, v.elevation)
        v.mousePressEvent(mouse(v, QEvent.Type.MouseButtonPress, (300, 200), Qt.MouseButton.LeftButton))
        v.mouseMoveEvent(mouse(v, QEvent.Type.MouseMove, (340, 180), Qt.MouseButton.LeftButton))
        v.mouseReleaseEvent(mouse(v, QEvent.Type.MouseButtonRelease, (340, 180), Qt.MouseButton.LeftButton))
        self.assertAlmostEqual(v.azimuth, start[0]-20)
        self.assertAlmostEqual(v.elevation, start[1]-10)
        v.mousePressEvent(mouse(v, QEvent.Type.MouseButtonPress, (300, 200), Qt.MouseButton.LeftButton))
        v.mouseMoveEvent(mouse(v, QEvent.Type.MouseMove, (300, -2000), Qt.MouseButton.LeftButton))
        self.assertEqual(v.elevation, -90)  # clamped (dragging up lowers the elevation)
        v.mouseReleaseEvent(mouse(v, QEvent.Type.MouseButtonRelease, (0, 0), Qt.MouseButton.LeftButton))
        v.mousePressEvent(mouse(v, QEvent.Type.MouseButtonPress, (300, 200), Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.ShiftModifier))
        v.mouseMoveEvent(mouse(v, QEvent.Type.MouseMove, (330, 210), Qt.MouseButton.LeftButton))
        self.assertEqual((v.pan.x(), v.pan.y()), (30, 10))
        v.mouseReleaseEvent(mouse(v, QEvent.Type.MouseButtonRelease, (0, 0), Qt.MouseButton.LeftButton))
        before = self.screen(v, 'P4').x()-self.screen(v, 'P1').x()
        center = QPointF(320, 220)
        v.wheelEvent(QWheelEvent(center, v.mapToGlobal(center), QPoint(), QPoint(0, 240), Qt.MouseButton.NoButton,
                                 Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
        self.assertAlmostEqual(v.zoom, 1.15**2)
        self.assertGreater(self.screen(v, 'P4').x()-self.screen(v, 'P1').x(), before)
        v.mouseDoubleClickEvent(None)
        self.assertEqual((v.azimuth, v.elevation, v.zoom), (*VIEWS['Isométrica'], 1.))
        self.assertEqual((v.pan.x(), v.pan.y()), (0, 0))

    def test_labels_mesh_and_hover_render(self):
        v = view()
        self.assertFalse(v.show_point_labels or v.show_sensor_labels)  # clean by default
        v.grab()
        v.show_point_labels = v.show_sensor_labels = True
        v.shape.pop('P5')
        v.grab()  # unmeasured point and labels
        point = self.screen(v, 'P2')
        v.mouseMoveEvent(mouse(v, QEvent.Type.MouseMove, (point.x(), point.y()), Qt.MouseButton.NoButton))
        v.config = ModalConfig(points=[['A', 0, 0], ['B', .5, 0], ['C', 1, 0]], outline=[[0, -.1], [1, -.1], [1, .1], [0, .1]])
        v.shape = {'A': 1., 'B': 0., 'C': -1.}
        v.grab()  # collinear points: no mesh, no error
        v.config = None
        v.grab()


if __name__ == '__main__':
    unittest.main()
