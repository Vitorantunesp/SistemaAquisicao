"""Adaptive Tukey force window, raw storage and post-processing treatment."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np

from ads1800_app.modal import ModalConfig, ModalSession, contact_window, windows, hit_spectra, analyze_hit
from ads1800_app.modal_post import PostSettings, prepare_data, treatment_config


def config(**values):
    return ModalConfig(**dict(dict(sample_rate=10000, duration=.2, pretrigger=.01, force_width=.01,
                                   force_window='Tukey adaptativa', bandpass_enabled=False,
                                   response_window='Retangular', force_factor=2.), **values))


def pulse(c, sign=1., offset=.3):
    """Half-sine contact with opposite-sign lobes before and after (hammer ringing)."""
    f = np.full(c.n, float(offset))
    p = c.pre
    f[p-3:p-1] += -5*sign
    f[p-1:p+9] += 100*sign*np.sin(np.pi*np.arange(1, 11)/11)
    f[p+9:p+14] += -8*sign*np.sin(np.pi*np.arange(1, 6)/6)
    f[p+14:p+60] += -2*sign*np.sin(np.arange(46))*np.exp(-np.arange(46)/15)
    return f


class AdaptiveWindowTests(unittest.TestCase):
    def test_lobes_removed_between_zero_crossings(self):
        c = config()
        f = pulse(c)
        w, info = contact_window(c, f)
        baseline = f-f[:c.pre//2].mean()
        self.assertEqual((info['start'], info['end']), (c.pre-1, c.pre+8))
        self.assertAlmostEqual(info['contact_ms'], 1.0)
        self.assertTrue(info['closed'])
        self.assertGreaterEqual((baseline*w).min(), 0)  # no opposite-sign force left
        self.assertEqual(w[info['start']-1], 0)
        self.assertEqual(w[info['end']+1], 0)
        self.assertGreater((baseline*w).sum()/baseline[c.pre-1:c.pre+9].sum(), .97)
        # Negative hammer polarity: same contact, mirrored.
        w2, info2 = contact_window(c, -pulse(c, 1., 0))
        self.assertEqual(info2['start'], info['start'])
        np.testing.assert_allclose(w2, w)

    def test_alpha_limits_and_spectra_follow_each_hit(self):
        f = pulse(config())
        rectangular = contact_window(config(force_taper=0), f)[0]
        self.assertEqual(set(np.unique(rectangular)), {0., 1.})
        hann = contact_window(config(force_taper=1), f)[0]
        self.assertLess(hann[config().pre-1], 1)
        c = config()
        acceleration = np.zeros(c.n)
        F, _, windowed, _ = hit_spectra(c, f, acceleration)
        np.testing.assert_allclose(windowed, (f-f[:c.pre//2].mean())*contact_window(c, f)[0])
        nominal = windows(c)[0]  # no hit: nominal pulse region
        self.assertEqual(nominal[0], 0)
        self.assertEqual(nominal[c.pre], 1)
        with self.assertRaises(ValueError):
            replace(c, force_taper=1.5).validate()

    def test_alerts_for_open_and_short_contacts(self):
        c = config()
        data = np.column_stack([np.arange(c.n)/c.sample_rate, pulse(c), np.zeros(c.n)])
        analysis = analyze_hit(c, data)
        self.assertAlmostEqual(analysis['contact']['contact_ms'], 1.0)
        self.assertFalse(any('cruzou zero' in i for i in analysis['issues']))
        open_force = data.copy()
        open_force[c.pre:, 1] = 50  # never returns to zero within the search window
        self.assertTrue(any('cruzou zero' in i for i in analyze_hit(c, open_force)['issues']))
        short = data.copy()
        short[:, 1] = 0
        short[c.pre, 1] = 100
        self.assertTrue(any('amostra' in i for i in analyze_hit(c, short)['issues']))


class RawStorageAndPostTreatmentTests(unittest.TestCase):
    def session(self, folder):
        c = config(force_window='Força', force_width=.003)
        session = ModalSession(Path(folder)/'run', c)
        t = np.arange(c.n-c.pre)/c.sample_rate
        for point, gain in [('P1', 1.), ('P2', -.5), ('P3', .7)]:
            for seed in range(2):
                rng = np.random.default_rng(seed)
                f = pulse(c)
                a = np.convolve(f-f[0], gain*np.exp(-40*t)*np.sin(2*np.pi*300*t))[:c.n]+rng.normal(0, 1e-3, c.n)
                record, _ = session.capture(point, np.column_stack([np.arange(c.n)/c.sample_rate, f, a]))
                session.review(record, True)
        return session

    def test_raw_signals_saved_and_contact_recorded(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            with np.load(session.directory/session.records[0]['file']) as saved:
                np.testing.assert_allclose(saved['force_raw']*saved['conversion_factors'][0], saved['force_N'])
                np.testing.assert_allclose(saved['force_N'], pulse(session.config))  # no baseline/filter/window
                self.assertEqual(saved['accelerations_raw'].shape, (session.config.n, 1))
            self.assertIsNone(session.records[0]['contact'])
            session.update_processing(force_window='Tukey adaptativa', force_width=.01)
            self.assertAlmostEqual(session.records[0]['contact']['contact_ms'], 1.0)
            self.assertIn('signal_storage', (session.directory/'session.json').read_text(encoding='utf-8'))

    def test_post_treatment_does_not_change_session(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            before = session.config
            settings = PostSettings(fmin=50, fmax=1000, exponential_end=.1, force_window='Tukey adaptativa',
                                    force_width=.01, force_taper=.3, bandpass_enabled=True, low_cut=20, high_cut=2000)
            data = prepare_data(session, settings)
            self.assertEqual(session.config, before)
            self.assertEqual(data.treatment['force_window'], 'Tukey adaptativa')
            self.assertTrue(data.treatment['bandpass_enabled'])
            self.assertTrue(np.isnan(data.frfs[:, data.frequency > 2000]).all())
            default = prepare_data(session, PostSettings(fmin=50, fmax=1000, exponential_end=.1))
            self.assertEqual(default.treatment['force_window'], 'Força')
            self.assertFalse(np.allclose(np.nan_to_num(data.frfs), np.nan_to_num(default.frfs)))
            with self.assertRaises(ValueError):  # fit band outside the post-processing filter
                prepare_data(session, replace(settings, fmax=3000))
            with self.assertRaises(ValueError):
                treatment_config(session.config, replace(settings, high_cut=6000))
            self.assertEqual(treatment_config(session.config, PostSettings(exponential_end=1, response_window='Exponencial')).response_window,
                             'Retangular')


class PostTreatmentUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate):
        deadline = time.monotonic()+20
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(predicate())

    def test_change_treatment_in_post_processor_then_apply_to_test(self):
        from PyQt6.QtWidgets import QMessageBox
        from ads1800_app.ui.modal import ModalApp
        from test_modal_post import raw_session
        with tempfile.TemporaryDirectory() as folder:
            session = raw_session(folder)
            window = ModalApp()
            errors = []
            window.error = errors.append
            try:
                with patch('ads1800_app.ui.modal.QFileDialog.getExistingDirectory', return_value=str(session.directory)):
                    window.open_session()
                post = window.post
                session = window.session
                self.assertEqual(post.treatment['force_window'].currentText(), session.config.force_window)
                self.assertEqual(post.treatment['response_window'].currentText(), 'Retangular')  # test used Hann
                post.fields['fmin'].setValue(20)
                post.fields['fmax'].setValue(115)
                post.fields['max_modes'].setValue(2)
                post.treatment['force_window'].setCurrentText('Tukey adaptativa')
                self.assertTrue(post.treatment['force_taper'].isEnabled())
                post.treatment['response_window'].setCurrentText('Exponencial')
                post.fields['exponential_end'].setValue(.05)
                post.compute()
                self.wait(lambda: not window.busy)
                self.assertFalse(errors, errors)
                self.assertEqual(post.result['treatment']['force_window'], 'Tukey adaptativa')
                self.assertEqual(session.config.force_window, 'Força')  # the test is untouched
                self.assertEqual(len(post.result['modes']), 2)
                post.treatment['bandpass_enabled'].setChecked(True)  # any change invalidates the fit
                self.assertIsNone(post.result)
                post.treatment['bandpass_enabled'].setChecked(False)
                with patch('ads1800_app.ui.modal_post.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
                    post.apply_to_session()
                self.wait(lambda: not window.busy)
                self.assertFalse(errors, errors)
                self.assertEqual(session.config.force_window, 'Tukey adaptativa')
                self.assertEqual(session.config.response_window, 'Exponencial')
                self.assertAlmostEqual(session.config.exponential_end, .05)
                post.load_treatment(replace(session.config, force_window='Hann'))
                post.restore_treatment.click()
                self.assertEqual(post.treatment['force_window'].currentText(), 'Tukey adaptativa')
            finally:
                window.close()


if __name__ == '__main__':
    unittest.main()
