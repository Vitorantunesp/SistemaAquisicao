"""Mean FRF magnitude of all points in post-processing."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

from ads1800_app.modal_post import average_frf_magnitude


class AverageFunctionTests(unittest.TestCase):
    def test_mean_of_magnitudes_not_complex(self):
        # Two points on opposite sides of a nodal line: complex mean cancels, magnitude mean does not.
        h = np.array([[1+1j, 2, np.nan], [-1-1j, 4, 3]])
        mean, count = average_frf_magnitude(h)
        np.testing.assert_allclose(mean, [np.sqrt(2), 3, 3])
        np.testing.assert_array_equal(count, [2, 2, 1])
        self.assertAlmostEqual(abs(np.mean(h[:, 0])), 0)  # what the complex mean would show
        mean, count = average_frf_magnitude(np.full((2, 2), np.nan))
        self.assertTrue(np.isnan(mean).all())
        np.testing.assert_array_equal(count, [0, 0])


class AverageUiTests(unittest.TestCase):
    def test_average_item_in_comparison(self):
        from PyQt6.QtWidgets import QApplication
        from ads1800_app.ui.modal import ModalApp
        from ads1800_app.ui.modal_post import AVERAGE_ITEM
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
                r = post.result
                n = len(r['point_ids'])
                self.assertEqual(post.point.count(), n+1)
                self.assertEqual(post.point.itemText(n), AVERAGE_ITEM)
                post.point.setCurrentIndex(n)
                mask = (r['frequency'] >= 20) & (r['frequency'] <= 115)
                expected = np.nanmean(np.abs(r['measured'][:, mask]), axis=0)
                np.testing.assert_allclose(post.comparison.values, expected, equal_nan=True)
                np.testing.assert_allclose(post.comparison.model, np.nanmean(np.abs(r['fitted'][:, mask]), axis=0))
                self.assertIn(f'{n} FRFs', post.comparison_labels[0].text())
                self.assertIn('Coerência média', post.comparison_labels[1].text())
                self.assertEqual(post.comparison_secondary.y_range, (0, 1.02))
                self.assertFalse(post.frf_view.isEnabled())
                self.assertIn('não é uma FRF física', post.error_label.text())
                self.assertEqual(len(post.comparison.frequency_markers), len(r['modes']))
                post.magnitude_scale.setCurrentText('dB')
                np.testing.assert_allclose(post.comparison.values, 20*np.log10(expected), equal_nan=True)
                post.comparison_x[0].setCurrentText('Log')
                self.assertTrue(post.comparison.log_x)
                post.comparison.grab()
                post.point.setCurrentIndex(0)  # back to one point: views enabled again
                self.assertTrue(post.frf_view.isEnabled())
                np.testing.assert_allclose(post.comparison.values, 20*np.log10(np.abs(r['measured'][0, mask])), equal_nan=True)
            finally:
                window.close()


if __name__ == '__main__':
    unittest.main()
