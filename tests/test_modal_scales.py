"""FRF magnitude scales (linear, dB, log), log frequency and round axis ticks."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
from PyQt6.QtWidgets import QApplication

from ads1800_app.ui.frf_view import frf_components, log10_positive, magnitude_values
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
        with self.assertRaises(ValueError):
            magnitude_values(h, 'Log')  # log magnitude was replaced by dB
        np.testing.assert_allclose(log10_positive([100, 1, 0, -1])[:2], [2, 0])
        self.assertTrue(np.isnan(log10_positive([0, -1])).all())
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


class NormalizedTests(unittest.TestCase):
    def test_normalized_percent(self):
        from ads1800_app.ui.modal import normalized_percent
        freq = np.array([0., 10, 20, 30])
        amplitude = np.array([2., 4, 1, 8])
        original = amplitude.copy()
        np.testing.assert_allclose(normalized_percent(freq, amplitude), [25, 50, 12.5, 100])
        np.testing.assert_allclose(normalized_percent(freq, amplitude, 20), [50, 100, 25, 200])  # max in shown band
        np.testing.assert_array_equal(amplitude, original)
        self.assertTrue(np.isnan(normalized_percent(freq, np.zeros(4))).all())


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
                self.assertEqual([window.axis_y['frf'].itemText(i) for i in range(window.axis_y['frf'].count())], ['Linear', 'dB'])
                self.assertEqual(set(window.axis_x), {'frf', 'phase', 'fft_force', 'coherence', 'fft_acceleration'})
                self.assertEqual(set(window.axis_y), {'frf', 'fft_force', 'fft_acceleration'})
                window.axis_y['frf'].setCurrentText('dB')
                self.assertIn('dB', window.plot_labels['frf'].text())
                self.assertFalse(frf.y_log_labels)
                with np.errstate(divide='ignore'):
                    np.testing.assert_allclose(frf.values, 20*np.log10(abs(h)), equal_nan=True)
                window.estimator.setCurrentText('H1 e H2')
                self.assertEqual(len(frf.overlays), 1)
                self.assertLess(np.nanmax(frf.overlays[0][0]), 100)  # overlay in dB too
                window.frf_view.setCurrentIndex(1)  # real part: dB does not apply
                self.assertFalse(window.axis_y['frf'].isEnabled())
                window.frf_view.setCurrentIndex(0)
                self.assertTrue(window.axis_y['frf'].isEnabled())
                # Frequency axes are independent.
                window.axis_x['frf'].setCurrentText('Log')
                self.assertTrue(frf.log_x)
                self.assertGreater(frf.x_range[0], 0)
                self.assertFalse(window.plots['phase'].log_x)
                window.axis_x['coherence'].setCurrentText('Log')
                self.assertTrue(window.plots['coherence'].log_x)
                # FFT of the force: log × log.
                fft = window.plots['fft_force']
                linear = np.array(fft.values)
                window.axis_y['fft_force'].setCurrentText('Log')
                window.axis_x['fft_force'].setCurrentText('Log')
                self.assertTrue(fft.y_log_labels and fft.log_x)
                np.testing.assert_allclose(fft.values, log10_positive(linear), equal_nan=True)
                # Normalized force spectrum: display only, % of the maximum in the shown band.
                window.axis_y['fft_force'].setCurrentText('Linear')
                frf_before = np.array(frf.values)
                record = window.session.records[0]
                with np.load(window.session.directory/record['file']) as saved:
                    stored_F = np.array(saved['F'])
                newtons = np.array(fft.values)
                window.force_normalized.setChecked(True)
                self.assertAlmostEqual(float(np.nanmax(fft.values)), 100)
                np.testing.assert_allclose(fft.values, newtons/np.nanmax(newtons)*100)
                self.assertIn('[%]', window.plot_labels['fft_force'].text())
                window.axis_y['fft_force'].setCurrentText('Log')  # % on decades: max at log10(100) = 2
                self.assertAlmostEqual(float(np.nanmax(fft.values)), 2)
                np.testing.assert_allclose(frf.values, frf_before, equal_nan=True)  # FRF unchanged
                with np.load(window.session.directory/record['file']) as saved:
                    np.testing.assert_array_equal(saved['F'], stored_F)  # nothing written
                window.force_normalized.setChecked(False)
                self.assertIn('[N]', window.plot_labels['fft_force'].text())
                window.axis_y['fft_force'].setCurrentText('Linear')
                np.testing.assert_allclose(fft.values, newtons)
                # PSD of the acceleration: log y with linear frequency.
                psd = window.plots['fft_acceleration']
                window.axis_y['fft_acceleration'].setCurrentText('Log')
                self.assertTrue(psd.y_log_labels)
                self.assertFalse(psd.log_x)
                self.assertEqual(psd.x_range[0], 0)
                self.assertFalse(window.plots['force'].log_x)
                for key in ('frf', 'fft_force', 'fft_acceleration'):
                    window.plots[key].grab()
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
                self.assertEqual(post.magnitude_scale.count(), 2)
                post.magnitude_scale.setCurrentText('dB')
                self.assertIn('dB', post.comparison_labels[0].text())
                self.assertFalse(post.comparison.y_log_labels)
                post.comparison_x[0].setCurrentText('Log')
                self.assertTrue(post.comparison.log_x)
                self.assertFalse(post.comparison_secondary.log_x)
                post.comparison_x[1].setCurrentText('Log')
                self.assertTrue(post.comparison_secondary.log_x)
                post.comparison.grab()
                post.frf_view.setCurrentIndex(2)
                self.assertFalse(post.magnitude_scale.isEnabled())
            finally:
                window.close()


if __name__ == '__main__':
    unittest.main()
