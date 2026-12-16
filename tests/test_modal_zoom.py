"""Original + windowed time signals and horizontal zoom in the Monitor."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication

from ads1800_app.modal import hit_spectra, processed_signals
from ads1800_app.ui.plots import ChannelCanvas


def wheel(canvas, x, steps):
    rect = canvas.plot_rect()
    position = QPointF(x, rect.center().y())
    event = QWheelEvent(position, canvas.mapToGlobal(position), QPoint(0, 0), QPoint(0, int(120*steps)),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    canvas.wheelEvent(event)


class CanvasZoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def canvas(self):
        canvas = ChannelCanvas('#000')
        canvas.resize(600, 300)
        canvas.zoomable_x = True
        canvas.times = np.linspace(0, 1, 100001)
        canvas.values = np.sin(2*np.pi*50*canvas.times)*np.exp(-5*canvas.times)
        canvas.set_full_view((0, 1), (-1.1, 1.1))
        return canvas

    def test_wheel_zooms_around_cursor_and_limits(self):
        canvas = self.canvas()
        rect = canvas.plot_rect()
        cursor = rect.left()+rect.width()*.25
        anchored = canvas.px_to_x(cursor, rect)
        wheel(canvas, cursor, 3)
        a, b = canvas.x_range
        self.assertAlmostEqual(b-a, .8**3, places=6)
        self.assertAlmostEqual(canvas.px_to_x(cursor, rect), anchored, places=6)  # point under the cursor stays
        wheel(canvas, cursor, -10)  # zooming out past the record restores it
        self.assertIsNone(canvas.zoom_range)
        self.assertEqual(canvas.x_range, (0, 1))
        self.assertEqual(canvas.y_range, (-1.1, 1.1))

    def test_clamp_vertical_autoscale_and_detail(self):
        canvas = self.canvas()
        canvas.set_zoom((.9, 1.3))  # beyond the end: shifted inside
        self.assertAlmostEqual(canvas.x_range[1], 1)
        self.assertAlmostEqual(canvas.x_range[1]-canvas.x_range[0], .4)
        self.assertLess(canvas.y_range[1], .1)  # small tail fills the plot
        canvas.set_zoom((.5, .5005))  # deep zoom: every sample drawn, no error
        canvas.grab()
        calls = []
        canvas.zoom_listeners.append(calls.append)
        canvas.reset_zoom()
        self.assertEqual(calls, [None])
        self.assertEqual(canvas.x_range, (0, 1))

    def test_drag_pans_inside_record(self):
        from PyQt6.QtGui import QMouseEvent
        from PyQt6.QtCore import QEvent
        canvas = self.canvas()
        canvas.set_zoom((.4, .5))
        rect = canvas.plot_rect()

        def mouse(kind, x, buttons):
            position = QPointF(x, rect.center().y())
            return QMouseEvent(kind, position, canvas.mapToGlobal(position), Qt.MouseButton.LeftButton,
                               buttons, Qt.KeyboardModifier.NoModifier)
        start = rect.left()+rect.width()/2
        canvas.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton))
        canvas.mouseMoveEvent(mouse(QEvent.Type.MouseMove, start+rect.width()/2, Qt.MouseButton.LeftButton))
        a, b = canvas.x_range
        self.assertAlmostEqual(a, .35, places=6)  # dragged right by half the view: earlier times
        self.assertAlmostEqual(b-a, .1, places=6)
        canvas.mouseMoveEvent(mouse(QEvent.Type.MouseMove, start+rect.width()*20, Qt.MouseButton.LeftButton))
        self.assertAlmostEqual(canvas.x_range[0], 0)  # stops at the start of the record
        canvas.mouseReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, start, Qt.MouseButton.NoButton))
        self.assertIsNone(canvas._drag)

    def test_not_zoomable_by_default(self):
        canvas = self.canvas()
        canvas.zoomable_x = False
        wheel(canvas, canvas.plot_rect().center().x(), 3)
        self.assertIsNone(canvas.zoom_range)


def wheel_mod(canvas, x, y, steps, modifiers):
    position = QPointF(x, y)
    event = QWheelEvent(position, canvas.mapToGlobal(position), QPoint(0, 0), QPoint(0, int(120*steps)),
                        Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
    canvas.wheelEvent(event)


def mouse_event(canvas, kind, x, y, button, buttons=None):
    from PyQt6.QtGui import QMouseEvent
    position = QPointF(x, y)
    return QMouseEvent(kind, position, canvas.mapToGlobal(position), button,
                       button if buttons is None else buttons, Qt.KeyboardModifier.NoModifier)


class GeneralZoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def canvas(self):
        canvas = ChannelCanvas('#000')
        canvas.resize(600, 300)
        canvas.times = np.linspace(0, 100, 1001)
        canvas.values = np.sin(canvas.times)
        canvas.x_range, canvas.y_range = (0, 100), (-2, 2)
        return canvas

    def test_zoom_is_default_and_survives_new_data(self):
        canvas = self.canvas()
        self.assertTrue(canvas.zoomable_x)
        canvas.set_zoom((10, 20))
        canvas.x_range = (0, 100)  # owner redraws with the full range
        self.assertEqual(canvas.x_range, (10, 20))
        canvas.reset_zoom()
        self.assertEqual(canvas.x_range, (0, 100))

    def test_vertical_zoom_with_shift(self):
        from PyQt6.QtCore import QEvent
        canvas = self.canvas()
        rect = canvas.plot_rect()
        wheel_mod(canvas, rect.center().x(), rect.center().y(), 2, Qt.KeyboardModifier.ShiftModifier)
        y0, y1 = canvas.y_range
        self.assertAlmostEqual(y1-y0, 4*.64, places=6)
        self.assertEqual(canvas.x_range, (0, 100))  # x untouched
        canvas.mouseDoubleClickEvent(mouse_event(canvas, QEvent.Type.MouseButtonDblClick, 10, 10, Qt.MouseButton.LeftButton))
        self.assertEqual(canvas.y_range, (-2, 2))

    def test_box_zoom_with_right_button(self):
        from PyQt6.QtCore import QEvent
        canvas = self.canvas()
        rect = canvas.plot_rect()
        x0, x1 = rect.left()+rect.width()*.2, rect.left()+rect.width()*.4
        ya, yb = rect.top()+rect.height()*.25, rect.top()+rect.height()*.75
        canvas.mousePressEvent(mouse_event(canvas, QEvent.Type.MouseButtonPress, x0, ya, Qt.MouseButton.RightButton))
        canvas.mouseMoveEvent(mouse_event(canvas, QEvent.Type.MouseMove, x1, yb, Qt.MouseButton.RightButton))
        canvas.grab()  # rubber band drawn
        canvas.mouseReleaseEvent(mouse_event(canvas, QEvent.Type.MouseButtonRelease, x1, yb, Qt.MouseButton.RightButton,
                                             Qt.MouseButton.NoButton))
        a, b = canvas.x_range
        self.assertAlmostEqual(a, 20, places=6)
        self.assertAlmostEqual(b, 40, places=6)
        self.assertAlmostEqual(canvas.y_range[0], -1, places=6)
        self.assertAlmostEqual(canvas.y_range[1], 1, places=6)

    def test_log_axis_zooms_in_decades(self):
        canvas = self.canvas()
        canvas.times = np.linspace(1, 1000, 10000)
        canvas.values = np.ones(10000)
        canvas.x_range = (1, 1000)
        canvas.log_x = True
        rect = canvas.plot_rect()
        wheel_mod(canvas, rect.left()+rect.width()/3, rect.center().y(), 1, Qt.KeyboardModifier.NoModifier)  # at 10 Hz
        a, b = canvas.x_range
        self.assertAlmostEqual(np.log10(b)-np.log10(a), 3*.8, places=6)
        self.assertAlmostEqual(canvas.px_to_x(rect.left()+rect.width()/3, rect), 10, places=4)

    def test_contexts_and_links(self):
        from ads1800_app.ui.plots import link_zoom
        a, b = self.canvas(), self.canvas()
        link_zoom(a, b)
        calls = []
        b.view_listeners.append(lambda: calls.append(1))
        a.set_zoom((30, 40))
        self.assertEqual(b.x_range, (30, 40))
        self.assertTrue(calls)
        a.zoom_context = 'live'
        self.assertEqual(a.x_range, (0, 100))  # other context: whole range
        a.zoom_context = None
        self.assertEqual(a.x_range, (30, 40))

    def test_stabilization_zoom(self):
        from PyQt6.QtCore import QEvent
        from ads1800_app.ui.stabilization import StabilizationCanvas
        canvas = StabilizationCanvas()
        canvas.resize(600, 400)
        mode = dict(frequency_hz=50., damping_ratio=.01, pole_order_index=0, pole_index=0, stability='estavel',
                    mac=None, warnings=[])
        canvas.set_result({'settings': {'fmin': 0, 'fmax': 100}, 'modes': [mode],
                           'stabilization': {'orders': [{'order': 2, 'modes': [mode]}]}})
        rect = canvas.plot_rect()
        wheel_mod(canvas, rect.center().x(), rect.center().y(), 3, Qt.KeyboardModifier.NoModifier)
        lo, hi = canvas.band()
        self.assertAlmostEqual(hi-lo, 100*.8**3, places=6)
        canvas.grab()
        canvas.mouseDoubleClickEvent(mouse_event(canvas, QEvent.Type.MouseButtonDblClick, rect.left()+2, rect.top()+2,
                                                 Qt.MouseButton.LeftButton))
        self.assertEqual(canvas.band(), (0, 100))


class MonitorWindowedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_original_and_windowed_with_linked_zoom(self):
        from ads1800_app.ui.modal import ModalApp, WINDOWED_COLOR
        from test_modal_h2 import FilesPostAndUiTests
        with tempfile.TemporaryDirectory() as folder:
            session = FilesPostAndUiTests().session(folder)
            session.update_processing(response_window='Exponencial', exponential_end=.05,
                                      force_window='Tukey adaptativa', force_width=.02)
            window = ModalApp()
            window.error = lambda exc: self.fail(exc)
            try:
                with patch('ads1800_app.ui.modal.QFileDialog.getExistingDirectory', return_value=str(session.directory)):
                    window.open_session()
                record = window.session.records[0]
                window.show_hit(record)
                c = window.session.config
                with np.load(window.session.directory/record['file']) as d:
                    force, acceleration = processed_signals(c, d['force_N'], d['acceleration_m_s2'])
                    _, _, wf, wa = hit_spectra(c, d['force_N'], d['acceleration_m_s2'])
                    stored = np.array(d['A'])
                for key, original, windowed in (('force', force, wf), ('acceleration', acceleration, wa)):
                    canvas = window.plots[key]
                    np.testing.assert_allclose(canvas.values, original)
                    self.assertEqual(len(canvas.overlays), 1)
                    np.testing.assert_allclose(canvas.overlays[0][0], windowed)
                    self.assertEqual(canvas.overlays[0][1], WINDOWED_COLOR)
                    self.assertIn('janelada', window.plot_labels[key].text())
                # Exponential: weight 1 at the trigger, the 5% residue at the last sample.
                self.assertAlmostEqual(wa[c.pre]/acceleration[c.pre], 1)
                self.assertAlmostEqual(wa[-1]/acceleration[-1], .05)
                # Linked zoom; buttons follow.
                self.assertFalse(window.zoom_buttons['force'].isEnabled())
                window.plots['force'].set_zoom((0, .05))
                self.assertEqual(window.plots['acceleration'].x_range, (0, .05))
                self.assertTrue(window.zoom_buttons['acceleration'].isEnabled())
                # A new hit keeps the zoom; a live frame does not change it.
                window.show_hit(window.session.records[1])
                self.assertEqual(window.plots['force'].x_range, (0, .05))
                window.plot('force', np.linspace(-5, 0, 50), np.zeros(50), live=True)
                self.assertEqual(window.plots['force'].x_range, (-5, 0))
                window.show_hit(window.session.records[1])
                self.assertEqual(window.plots['force'].x_range, (0, .05))
                # Spectral plots zoom too; magnitude and phase follow each other.
                window.plots['frf'].set_zoom((20, 60))
                self.assertEqual(window.plots['phase'].x_range, (20, 60))
                window.plots['frf'].reset_zoom()
                window.zoom_buttons['force'].click()
                self.assertIsNone(window.plots['force'].zoom_range)
                self.assertIsNone(window.plots['acceleration'].zoom_range)
                self.assertFalse(window.zoom_buttons['force'].isEnabled())
                with np.load(window.session.directory/record['file']) as d:
                    np.testing.assert_array_equal(d['A'], stored)  # display only
            finally:
                window.close()


if __name__ == '__main__':
    unittest.main()
