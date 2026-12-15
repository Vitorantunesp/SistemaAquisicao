"""H2 and Hv estimators: math, files, post-processing and Monitor display."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from ads1800_app.modal import ModalConfig, ModalSession, ensemble, hit_spectra
from ads1800_app.modal_post import PostSettings, prepare_data


def config():
    return ModalConfig(sample_rate=1000, duration=.5, pretrigger=.02, bandpass_enabled=False,
                       force_window='Retangular', response_window='Retangular', force_width=.01)


def record(c, seed, force_noise=0., response_noise=0.):
    rng = np.random.default_rng(seed)
    f = np.zeros(c.n)
    f[c.pre:c.pre+3] = [5, 10, 5]
    t = np.arange(c.n-c.pre)/c.sample_rate
    a = np.convolve(f, np.exp(-20*t)*np.sin(2*np.pi*60*t))[:c.n]
    return f+rng.normal(0, force_noise, c.n), a+rng.normal(0, response_noise, c.n)


def spectra(c, hits):
    return [dict(zip(('F', 'A'), hit_spectra(c, f, a)[:2])) for f, a in hits]


class EstimatorTests(unittest.TestCase):
    def test_single_hit_identical_and_ratio_is_coherence(self):
        c = config()
        one = spectra(c, [record(c, 0, .01, .01)])
        np.testing.assert_allclose(ensemble(c, one, 'H2')[1], ensemble(c, one, 'H1')[1])
        many = spectra(c, [record(c, s, .02, .05) for s in range(6)])
        _, h1, coherence = ensemble(c, many, 'H1')
        h2 = ensemble(c, many, 'H2')[1]
        ok = np.isfinite(h1) & np.isfinite(h2)
        np.testing.assert_allclose(abs(h1[ok])/abs(h2[ok]), coherence[ok], rtol=1e-9)
        self.assertTrue(np.all(abs(h2[ok]) >= abs(h1[ok])*(1-1e-12)))
        hv = ensemble(c, many, 'Hv')[1]
        np.testing.assert_allclose(abs(hv[ok]), np.sqrt(abs(h1[ok])*abs(h2[ok])))  # geometric mean
        np.testing.assert_allclose(hv[ok], h1[ok]/np.sqrt(coherence[ok]))
        np.testing.assert_allclose(np.angle(hv[ok]), np.angle(h1[ok]), atol=1e-9)  # same phase
        self.assertTrue(np.all((abs(hv[ok]) >= abs(h1[ok])*(1-1e-12)) & (abs(hv[ok]) <= abs(h2[ok])*(1+1e-12))))
        np.testing.assert_allclose(ensemble(c, one, 'Hv')[1], ensemble(c, one, 'H1')[1])
        with self.assertRaises(ValueError):
            ensemble(c, many, 'H3')
        with self.assertRaises(ValueError):
            ensemble(c, many, 'H4')

    def test_force_noise_biases_h1_not_h2(self):
        c = config()
        clean = ensemble(c, spectra(c, [record(c, 0)]), 'H1')[1]
        noisy = spectra(c, [record(c, s, force_noise=.3) for s in range(40)])
        freq = ensemble(c, noisy)[0]
        band = (freq > 20) & (freq < 150)
        err1 = np.median(abs(abs(ensemble(c, noisy, 'H1')[1][band])/abs(clean[band])-1))
        err2 = np.median(abs(abs(ensemble(c, noisy, 'H2')[1][band])/abs(clean[band])-1))
        self.assertLess(err2, err1)


class FilesPostAndUiTests(unittest.TestCase):
    def session(self, folder):
        c = config()
        session = ModalSession(Path(folder)/'run', c)
        for point in ('P1', 'P2', 'P3'):
            for seed in range(3):
                f, a = record(c, seed, .02, .05)
                captured, _ = session.capture(point, np.column_stack([np.arange(c.n)/c.sample_rate, f, a]))
                session.review(captured, True)
        return session

    def test_csv_post_and_monitor(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            path = session.directory/'frf_ponto_1.csv'
            header = path.read_text(encoding='utf-8').splitlines()[0].split(';')
            self.assertEqual(header[:7], ['Hz', 'H1_real_m_s2_N', 'H1_imag_m_s2_N', 'H1_modulo_m_s2_N', 'fase_graus',
                                          'coerencia', 'fase_desdobrada_graus'])
            self.assertEqual(header[7:], ['H2_real_m_s2_N', 'H2_imag_m_s2_N', 'H2_modulo_m_s2_N', 'H2_fase_graus',
                                          'Hv_real_m_s2_N', 'Hv_imag_m_s2_N', 'Hv_modulo_m_s2_N', 'Hv_fase_graus'])
            table = np.loadtxt(path, delimiter=';', skiprows=1)
            h2 = ensemble(session.config, session.hits('P1'), 'H2')[1]
            np.testing.assert_allclose(table[:, 9], abs(h2), equal_nan=True)
            hv = ensemble(session.config, session.hits('P1'), 'Hv')[1]
            np.testing.assert_allclose(table[:, 13], abs(hv), equal_nan=True)

            h1_data = prepare_data(session, PostSettings(fmin=20, fmax=200, exponential_end=1))
            h2_data = prepare_data(session, PostSettings(fmin=20, fmax=200, exponential_end=1, estimator='H2'))
            self.assertEqual(h2_data.treatment['estimator'], 'H2')
            np.testing.assert_allclose(h1_data.coherence, h2_data.coherence, equal_nan=True)
            self.assertFalse(np.allclose(np.nan_to_num(h1_data.frfs), np.nan_to_num(h2_data.frfs)))
            hv_data = prepare_data(session, PostSettings(fmin=20, fmax=200, exponential_end=1, estimator='Hv'))
            self.assertEqual(hv_data.treatment['estimator'], 'Hv')
            self.assertTrue(any('Hv' in w for w in hv_data.warnings))
            with self.assertRaises(ValueError):
                PostSettings(estimator='H3').validate(500)
            with self.assertRaises(ValueError):
                PostSettings(estimator='H4').validate(500)

            from PyQt6.QtWidgets import QApplication
            from ads1800_app.ui.modal import ModalApp
            app = QApplication.instance() or QApplication([])
            window = ModalApp()
            window.error = lambda exc: self.fail(exc)
            try:
                with patch('ads1800_app.ui.modal.QFileDialog.getExistingDirectory', return_value=str(session.directory)):
                    window.open_session()
                frf = window.plots['frf']
                self.assertEqual(frf.overlays, [])
                window.estimator.setCurrentText('H2')
                self.assertIn('FRF H2', window.plot_labels['frf'].text())
                np.testing.assert_allclose(frf.values, abs(h2), equal_nan=True)
                window.estimator.setCurrentText('H1 e H2')
                self.assertEqual(len(frf.overlays), 1)
                np.testing.assert_allclose(frf.overlays[0][0], abs(h2), equal_nan=True)
                self.assertEqual(len(window.plots['phase'].overlays), 1)
                # Scale follows H1; the H2 overlay widens it by at most half of H1's span.
                main = frf.values[np.isfinite(frf.values)]
                span = main.max()-main.min()
                self.assertGreater(frf.y_range[1], main.max())
                self.assertLessEqual(frf.y_range[1], main.max()+span/2+.1*(2*span))
                frf.grab()
                window.frf_view.setCurrentIndex(3)  # unwrapped phase also overlays
                self.assertEqual(len(window.plots['phase'].overlays), 1)
                window.frf_view.setCurrentIndex(0)
                window.estimator.setCurrentText('Hv')
                np.testing.assert_allclose(frf.values, abs(hv), equal_nan=True)
                self.assertEqual(frf.overlays, [])
                window.estimator.setCurrentText('H1, H2 e Hv')
                self.assertEqual([color for _, color in frf.overlays], ['#ea580c', '#0891b2'])
                np.testing.assert_allclose(frf.overlays[1][0], abs(hv), equal_nan=True)
                self.assertIn('Hv', window.plot_labels['frf'].text())
                self.assertEqual([window.estimator.itemText(i) for i in range(window.estimator.count())],
                                 ['H1', 'H2', 'Hv', 'H1 e H2', 'H1, H2 e Hv'])
                frf.grab()
                window.post.estimator.setCurrentText('Hv')
                self.assertEqual(window.post.settings().estimator, 'Hv')
                app.processEvents()
            finally:
                window.close()


if __name__ == '__main__':
    unittest.main()
