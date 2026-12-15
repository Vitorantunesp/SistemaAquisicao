"""FRF magnitude scales (linear, dB, log), log frequency and round axis ticks."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
from PyQt6.QtWidgets import QApplication

from ads1800_app.ui.frf_view import frf_components, magnitude_values
from ads1800_app.ui.plots import ChannelCanvas, log_ticks, nice_ticks


class TickTests(unittest.TestCase):
    def test_nice_ticks_are_round_and_inside(self):
        ticks = nice_ticks(-1.248, 18.94, 5)
        self.assertEqual(ticks, [0, 5, 10, 15])
        self.assertEqual(nice_ticks(0, 500, 5), [0, 100, 200, 300, 400, 500])
        self.assertEqual(nice_ticks(0, 1, 5), [0, .25, .5, .75, 1])
        for low, high in [(.0013, .0071), (-3.2e5, 7.7e5), (12.3, 12.9)]:
            ticks = nice_ticks(low, high, 5)
            self.assertTrue(all(low-1e-12 <= t <= high+1e-12 for t in ticks))
            steps = np.diff(ticks)
            self.assertTrue(np.allclose(steps, steps[0]))
            mantissa = steps[0]/10**np.floor(np.log10(steps[0]))
            self.assertTrue(any(np.isclose(mantissa, m) for m in (1, 2, 2.5, 5)))

    def test_log_ticks_per_decade(self):
        np.testing.assert_allclose(log_ticks(-2, 1, 20), np.log10([.01, .02, .05, .1, .2, .5, 1, 2, 5, 10]))
        np.testing.assert_allclose(log_ticks(-6, 3, 5), [-6, -4, -2, 0, 2][:len(log_ticks(-6, 3, 5))])
        self.assertLessEqual(len(log_ticks(-6, 3, 5)), 5)

    def test_magnitude_values(self):
        h = np.array([10, 1, .1, 0, np.nan], complex)
        linear, label = magnitude_values(h, 'Linear')
        np.testing.assert_allclose(linear[:4], [10, 1, .1, 0])
        db, label = magnitude_values(h, 'dB')
        np.testing.assert_allclose(db[:3], [20, 0, -20])
        self.assertTrue(np.isnan(db[3]) and np.isnan(db[4]))
        self.assertIn('dB ref. 1 (m/s²)/N', label)
        logged, label = magnitude_values(h, 'Log')
        np.testing.assert_allclose(logged[:3], [1, 0, -1])
        self.assertIn('log', label)
        # Real/imaginary views stay linear and signed.
        real = frf_components(np.array([-2+1j]), 2, magnitude='dB')
        self.assertEqual(real[0][0][0], -2)

    def test_canvas_log_labels(self):
        app = QApplication.instance() or QApplication([])
        canvas = ChannelCanvas('#000')
        canvas.resize(500, 300)
        canvas.times = np.linspace(1, 100, 50)
        canvas.values = np.linspace(-2, 1, 50)
        canvas.x_range, canvas.y_range = (1, 100), (-2.1, 1.1)
        canvas.y_log_labels = True
        self.assertEqual(canvas.y_text(-1), '0.1')
        self.assertTrue(set(np.round(canvas.y_ticks(canvas.plot_rect()), 6)) <= set(np.round(np.log10([.01, .02, .05, .1, .2, .5, 1, 2, 5, 10]), 6)))
        canvas.grab()
        canvas.y_log_labels = False
        self.assertEqual(canvas.y_text(-1), '-1')
        canvas.wrap_period, canvas.y_range = 360, (-180, 180)
        self.assertEqual(canvas.y_ticks(canvas.plot_rect()), [-180, -90, 0, 90, 180])
        app.processEvents()


class ScaleUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_monitor_and_post_scales(self):
        from ads1800_app.ui.modal import ModalApp
        from ads1800_app.modal import ensemble
        from test_modal_post import raw_session
        with tempfile.TemporaryDirectory() as folder:
            session = raw_session(folder)
            window = ModalApp()
            errors = []
            window.error = errors.append
            try:
                with patch('ads1800_app.ui.modal.QFileDialog.getExistingDirectory', return_value=str(session.directory)):
                    window.open_session()
                h = ensemble(window.session.config, window.session.hits('P1'))[1]
                frf = window.plots['frf']
                window.magnitude_scale.setCurrentText('dB')
                self.assertIn('dB', window.plot_labels['frf'].text())
                self.assertFalse(frf.y_log_labels)
                with np.errstate(divide='ignore'):
                    np.testing.assert_allclose(frf.values, 20*np.log10(abs(h)), equal_nan=True)
                window.magnitude_scale.setCurrentText('Log')
                self.assertTrue(frf.y_log_labels)
                window.frf_view.setCurrentIndex(1)  # real part: no log labels
                self.assertFalse(frf.y_log_labels)
                window.frf_view.setCurrentIndex(0)
                window.estimator.setCurrentText('H1 e H2')
                self.assertEqual(len(frf.overlays), 1)
                self.assertLess(np.nanmax(frf.overlays[0][0]), 10)  # overlay converted to log10 too
                window.log_frequency.setChecked(True)
                for key in ('frf', 'phase', 'coherence', 'fft_force', 'fft_acceleration'):
                    self.assertTrue(window.plots[key].log_x, key)
                    self.assertGreater(window.plots[key].x_range[0], 0, key)
                self.assertFalse(window.plots['force'].log_x)
                frf.grab()
                post = window.post
                post.fields['fmin'].setValue(20)
                post.fields['fmax'].setValue(115)
                post.fields['max_modes'].setValue(2)
                post.compute()
                deadline = time.monotonic()+20
                while window.busy and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.01)
                self.assertFalse(errors, errors)
                post.magnitude_scale.setCurrentText('Log')
                post.log_frequency.setChecked(True)
                self.assertTrue(post.comparison.y_log_labels)
                self.assertTrue(post.comparison.log_x and post.comparison_secondary.log_x)
                self.assertLess(np.nanmax(post.comparison.model), 10)
                post.comparison.grab()
                post.magnitude_scale.setCurrentText('dB')
                self.assertFalse(post.comparison.y_log_labels)
                self.assertIn('dB', post.comparison_labels[0].text())
            finally:
                window.close()


if __name__ == '__main__':
    unittest.main()
