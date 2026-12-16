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
