"""Assistant fixes: incremental partial record, pretrigger margin, specific cut reasons."""
import time
import unittest
from dataclasses import asdict, replace

import numpy as np

from ads1800_app.modal import ModalConfig
from ads1800_app.modal_coherence import setup_projection
from ads1800_app.modal_setup import GrowingRecord, confirmation_capture


def final():
    return ModalConfig(sample_rate=2000, duration=1, pretrigger=.02, threshold=50, bandpass_enabled=False)


def record(capture, peak, threshold, length=None):
    """A hit recorded with ``capture``; the capture trigger (threshold) falls at index capture.pre."""
    n = length or capture.n
    f = np.zeros(n)
    rise = peak*np.sin(np.pi*np.arange(12)/12)
    k = int(np.argmax(rise >= threshold))
    f[capture.pre-k:capture.pre-k+12] = rise
    return {'config': asdict(capture), 'data': np.column_stack([np.arange(n)/capture.sample_rate, f, np.zeros(n)])}


class GrowingRecordTests(unittest.TestCase):
    def test_same_array_and_linear_cost(self):
        rows, growing = [], GrowingRecord()
        rng = np.random.default_rng(0)
        for _ in range(50):
            rows.extend(map(tuple, rng.normal(size=(137, 3))))
            np.testing.assert_array_equal(growing.update(rows), np.asarray(rows))
        growing.reset()
        self.assertEqual(growing.update([]).size, 0)
        # 200k rows checked every 2k rows: incremental stays far below re-conversion.
        rows = [(float(i), 0., 0.) for i in range(200_000)]
        start = time.perf_counter()
        growing = GrowingRecord()
        for end in range(2000, len(rows)+1, 2000):
            growing.update(rows[:end])
        incremental = time.perf_counter()-start
        start = time.perf_counter()
        for end in range(2000, 40_001, 2000):  # a fifth of the work, done the old way
            np.asarray(rows[:end])
        old_fifth = time.perf_counter()-start
        self.assertLess(incremental, 5*old_fifth)


class PretriggerMarginTests(unittest.TestCase):
    def test_confirmation_capture_adds_margin(self):
        c = final()
        capture = confirmation_capture(c, 8)
        self.assertAlmostEqual(capture.pretrigger-c.pretrigger, max(.01, .5*c.pretrigger))
        self.assertGreaterEqual(capture.duration, 8)
        self.assertEqual((capture.force_window, capture.response_window, capture.exponential_end), ('Retangular', 'Retangular', 1))

    def test_lower_final_threshold_no_longer_fails(self):
        c = final()
        old_style = replace(c, duration=10)  # previous behaviour: exactly the final pretrigger
        hit = record(old_style, 100, 50)
        data, reason = setup_projection(hit, replace(c, threshold=30))
        self.assertIsNone(data)
        self.assertIn('antes do trigger', reason)
        hit = record(confirmation_capture(c, 8), 100, 50)  # with margin
        data, reason = setup_projection(hit, replace(c, threshold=30))
        self.assertIsNone(reason)
        self.assertEqual(data.shape, (c.n, 3))

    def test_specific_reasons(self):
        c = final()
        capture = confirmation_capture(c, 8)
        weak = record(capture, 40, 20)
        self.assertIn('não atingiu o limiar', setup_projection(weak, c)[1])
        short = record(capture, 100, 50, length=capture.pre+100)
        reason = setup_projection(short, c)[1]
        self.assertIn('depois do trigger', reason)
        self.assertIn('observação máxima', reason)


if __name__ == '__main__':
    unittest.main()
