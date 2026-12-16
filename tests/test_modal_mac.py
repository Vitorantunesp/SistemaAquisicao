"""MAC matrix, mode complexity, export and the MAC tab."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import csv
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from ads1800_app.modal_post import mac_matrix, mac_pairs, mode_complexity, mode_vectors


def mode(values, imag=None, f=10.):
    names = [f'P{i+1}' for i in range(len(values))]
    m = {'frequency_hz': f, 'shape': dict(zip(names, map(float, values)))}
    if imag is not None:
        m['shape_imag'] = dict(zip(names, map(float, imag)))
    return m


class MacFunctionTests(unittest.TestCase):
    def test_mac_values(self):
        modes = [mode([1, 2, -1]), mode([-2, -4, 2]), mode([1, -.5, 0]), mode([1, -1, -1])]
        m = mac_matrix(modes)
        np.testing.assert_allclose(np.diag(m), 1)
        self.assertAlmostEqual(m[0, 1], 1)       # same shape, scale and sign do not matter
        self.assertAlmostEqual(m[0, 2], 0)       # orthogonal
        self.assertAlmostEqual(m[0, 3], 0)
        self.assertAlmostEqual(mac_matrix([modes[0], mode([1, 1, 1])])[0, 1], 4/18)  # |2|²/(6·3)
        np.testing.assert_allclose(m, m.T)
        self.assertEqual(mac_pairs(m, .9), [(0, 1, 1.0)])
        # Complex shapes: a constant phase rotation is the same shape.
        rotated = np.array([1, 2, -1])*np.exp(1j*.7)
        self.assertAlmostEqual(mac_matrix([modes[0], mode(rotated.real, rotated.imag)])[0, 1], 1)

    def test_common_points_and_empty(self):
        a, b = mode([1, 2, 3]), mode([1, 2])
        names, vectors = mode_vectors([a, b])
        self.assertEqual(names, ['P1', 'P2'])
        self.assertEqual(vectors.shape, (2, 2))
        self.assertEqual(mac_matrix([]).shape, (0, 0))
        self.assertTrue(np.isnan(mac_matrix([mode([0, 0]), mode([1, 1])])[0, 1]))

    def test_complexity(self):
        self.assertEqual(mode_complexity(mode([1, -2, 3])), {'mpc': 1.0, 'mpd_deg': 0.0})
        c = mode_complexity(mode([1, 0], [0, 1]))
        self.assertAlmostEqual(c['mpc'], 0)
        self.assertAlmostEqual(c['mpd_deg'], 45)
        slight = mode_complexity(mode([1, 1, -1], [.05, -.05, 0]))
        self.assertGreater(slight['mpc'], .98)
        self.assertGreater(slight['mpd_deg'], 0)


class MacUiTests(unittest.TestCase):
    def test_mac_tab_and_export(self):
        from PyQt6.QtWidgets import QApplication
        from ads1800_app.ui.modal import ModalApp
        from test_modal_post import raw_session
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            session = raw_session(folder)
            window = ModalApp()
            errors = []
            window.error = errors.append
            try:
                with patch('ads1800_app.ui.modal.QFileDialog.getExistingDirectory', return_value=str(session.directory)):
                    window.open_session()
                post = window.post
                post.fields['fmin'].setValue(20)
                post.fields['fmax'].setValue(115)
                post.fields['max_modes'].setValue(2)
                post.compute()
                deadline = time.monotonic()+20
                while window.busy and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(.01)
                self.assertFalse(errors, errors)
                page = post.mac_page
                modes = post.result['modes']
                np.testing.assert_allclose(page.canvas.matrix, mac_matrix(modes))
                self.assertEqual(len(page.canvas.labels), len(modes))
                self.assertIn('Sem pares', page.pairs.text())
                self.assertIn('MPC', page.complexity.text())
                # Two nearly identical shapes are flagged (red outline, listed pair).
                page.set_modes([mode([1, 2, -1], f=10), mode([1, 2.1, -.9], f=11), mode([1, -1, -1], f=30)])
                self.assertIn('M1 × M2', page.pairs.text())
                self.assertNotIn('M1 × M3', page.pairs.text())
                page.threshold.setValue(.999)
                self.assertIn('Sem pares', page.pairs.text())
                page.set_modes(modes)
                page.resize(600, 500)
                page.grab()
                out = Path(folder)/'export'
                from ads1800_app.modal_post import export_results
                export_results(post.result, out)
                with (out/'mac.csv').open(encoding='utf-8-sig') as stream:
                    rows = list(csv.reader(stream, delimiter=';'))
                self.assertEqual(len(rows), len(modes)+1)
                self.assertAlmostEqual(float(rows[1][1]), 1, places=5)
                post.invalidate()
                self.assertEqual(len(page.canvas.matrix), 0)
            finally:
                window.close()


if __name__ == '__main__':
    unittest.main()
