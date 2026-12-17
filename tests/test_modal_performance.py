"""Optimizations keep the results: one-pass estimators, light opening, caches,
background writes and the vectorized trigger."""
import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from ads1800_app.modal import (ESTIMATORS, ImpactCapture, ModalConfig, ModalSession, ensemble, frf_estimates,
                               reliable_phase_bins)
from ads1800_app.modal_post import PostSettings, prepare_data
from ads1800_app.modal_setup import GrowingRecord
from ads1800_app.modal_store import BackgroundWriter, SpectraCache, npz_shapes, spectra_cache
from ads1800_app.ui.workers import device_shutdown, drain
from reference_capture import ReferenceCapture
from test_modal_manage import config, hit


class EstimatorTests(unittest.TestCase):
    def test_one_pass_equals_each_estimator(self):
        c = config()
        rng = np.random.default_rng(1)
        hits = [{'F': rng.normal(size=c.n//2+1)+1j*rng.normal(size=c.n//2+1),
                 'A': rng.normal(size=c.n//2+1)+1j*rng.normal(size=c.n//2+1)} for _ in range(4)]
        for main in ESTIMATORS:
            others = tuple(e for e in ESTIMATORS if e != main)
            freq, estimates, coherence, force = frf_estimates(c, hits, (main, *others))
            reference = ensemble(c, hits, main)
            np.testing.assert_array_equal(freq, reference[0])
            np.testing.assert_array_equal(coherence, reference[2])
            for name in ESTIMATORS:
                np.testing.assert_array_equal(estimates[name], ensemble(c, hits, name)[1])
            h1 = estimates['H1']
            np.testing.assert_array_equal(reliable_phase_bins(c, hits, h1, coherence, force),
                                          reliable_phase_bins(c, hits, h1, coherence))
        self.assertTrue(np.isnan(frf_estimates(c, [])[1]['Hv']).all())


class SessionStorageTests(unittest.TestCase):
    def make(self, folder, count=3, background=False):
        c = config()
        session = ModalSession(Path(folder)/'run', c)
        if background:
            session.start_background_writes()
        for i in range(count):
            record, _ = session.capture('P1', hit(c, seed=i))
            session.review(record, True)
        return session

    def test_open_reads_headers_and_checks_values_on_use(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.make(folder)
            first = session.directory/session.records[0]['file']
            self.assertEqual(npz_shapes(first)['responses_A'], (2, session.config.n//2+1))
            spectra_cache.clear()
            with patch('numpy.load', side_effect=AssertionError('opening must not decompress')):
                restored = ModalSession.load(session.directory)
            self.assertEqual(len(restored.records), 3)
            # Non-finite values are still refused, when the capture is used.
            with np.load(first) as data:
                content = {k: data[k] for k in data.files}
            content['F'] = content['F'].copy()
            content['F'][3] = np.nan
            np.savez_compressed(first, **content)
            spectra_cache.clear()
            with self.assertRaisesRegex(ValueError, 'incompleto ou inválido'):
                ModalSession.load(session.directory).hits('P1')
            # Wrong shapes are still refused at opening.
            content['F'] = content['F'][:-1]
            np.savez_compressed(first, **content)
            with self.assertRaisesRegex(ValueError, 'incompleto ou inválido'):
                ModalSession.load(session.directory)

    def test_missing_capture_file_is_reported_not_fatal(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.make(folder)
            (session.directory/session.records[-1]['file']).unlink()
            restored = ModalSession.load(session.directory)
            self.assertEqual(len(restored.records), 2)
            self.assertIn('1 captura(s) sem arquivo', restored.load_warnings[0])

    def test_background_writes_match_immediate_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            immediate = self.make(Path(folder)/'a')
            background = self.make(Path(folder)/'b', background=True)
            # Readable from memory before the file exists on disk, identical after.
            record = background.records[-1]
            data = background.read_capture(record['file'], ('force_N', 'F'))
            background.flush()
            with np.load(background.directory/record['file']) as saved:
                np.testing.assert_array_equal(saved['force_N'], data['force_N'])
                np.testing.assert_array_equal(saved['F'], data['F'])
            for name in ('frf_ponto_1.csv', 'frf_ponto_1_acelerometro_2.csv'):
                self.assertEqual((immediate.directory/name).read_text(), (background.directory/name).read_text())
            self.assertFalse(list(background.directory.glob('*.tmp')))
            self.assertEqual(background.close(), [])
            self.assertIsNone(background.writer)
            self.assertEqual(len(ModalSession.load(background.directory).hits('P1')), 3)

    def test_changes_wait_for_pending_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.make(folder, background=True)
            session.update_processing(response_window='Exponencial', exponential_end=.05)
            session.delete([session.records[0]])
            session.close()
            restored = ModalSession.load(session.directory)
            self.assertEqual(len(restored.records), 2)
            self.assertEqual(restored.config.response_window, 'Exponencial')
            self.assertEqual(len(list(restored.directory.glob('impacto_*.npz'))), 2)

    def test_post_processing_cache_keeps_results(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.make(folder)
            settings = PostSettings(fmin=5, fmax=400, min_hits=1)
            cached = prepare_data(session, settings, 0)
            spectra_cache.clear()
            fresh = prepare_data(session, settings, 0)
            np.testing.assert_array_equal(cached.frfs, fresh.frfs)
            np.testing.assert_array_equal(cached.coherence, fresh.coherence)
            other = prepare_data(session, PostSettings(fmin=5, fmax=400, min_hits=1, exponential_end=.1), 0)
            self.assertFalse(np.allclose(other.frfs, fresh.frfs, equal_nan=True))


class CacheAndWriterTests(unittest.TestCase):
    def test_cache_is_bounded_and_read_only(self):
        cache = SpectraCache(max_bytes=3*8*10)
        for key in range(5):
            cache.put(key, {'x': np.zeros(10)})
        self.assertEqual(list(cache.entries), [2, 3, 4])
        value = cache.get(4, lambda: self.fail('cached'))
        with self.assertRaises(ValueError):
            value['x'][0] = 1

    def test_newer_job_replaces_waiting_one_and_errors_are_kept(self):
        writer = BackgroundWriter()
        done = []
        with writer.condition:  # the thread cannot take a job while both are submitted
            writer.submit('k', lambda: done.append('old'))
            writer.submit('k', lambda: done.append('new'))
            writer.submit('bad', lambda: 1/0)
        errors = writer.close()
        self.assertEqual(done, ['new'])
        self.assertEqual(errors[0][0], 'bad')


def stream(seed, fs=1000, sensors=2, quiet=(.02, .02)):
    rng = np.random.default_rng(seed)
    extra = [dict(name='A2', channel=2, position=[.5, .5], factor=1, limits=[-100, 100])][:sensors-1]
    c = ModalConfig(sample_rate=fs, duration=.25, pretrigger=.02, threshold=10., bandpass_enabled=False,
                    polarity=['Positivo', 'Negativo', 'Absoluto'][seed % 3], points=[['P1', 0, 0], ['P2', 1, 0]],
                    additional_accelerometers=extra, quiet_duration=.1, rearm_noise_limits=quiet[:sensors])
    count = 3*fs
    t = 50+np.arange(count)/fs
    force = rng.normal(0, .3, count)
    acceleration = rng.normal(0, .005, (count, sensors))
    for _ in range(6):
        k = int(rng.integers(0, count-60))
        force[k:k+6] += rng.choice([-1, 1])*rng.uniform(5, 40)*np.array([.3, .8, 1, .8, .4, .1])
        acceleration[k:k+50] += rng.normal(0, .1, (50, sensors))
    return c, t, force, acceleration, rng


class VectorizedTriggerTests(unittest.TestCase):
    def test_same_captures_and_state_as_per_sample_trigger(self):
        captures = 0
        for seed in range(40):
            c, t, force, acceleration, rng = stream(seed, quiet=(.02, .02) if seed % 4 else ())
            new, old = ImpactCapture(c), ReferenceCapture(c)
            new.arm('P1')
            old.arm('P1')
            position = 0
            while position < len(t):
                size = int(rng.integers(1, 250))
                part = slice(position, position+size)
                a, b = new.feed(t[part], force[part], acceleration[part]), old.feed(t[part], force[part], acceleration[part])
                self.assertEqual(a is None, b is None)
                if a is not None:
                    captures += 1
                    self.assertEqual(a[0], b[0])
                    np.testing.assert_array_equal(a[1], b[1])
                self.assertEqual(new.pending is None, old.pending is None)
                if new.pending is not None:
                    np.testing.assert_array_equal(new.pending, np.asarray(old.pending))
                self.assertEqual((new.armed, new.below, new.quiet_armed, new.ready),
                                 (old.armed, old.below, old.quiet_armed, old.ready))
                self.assertEqual((new._quiet_cached, new._quiet_checked), (old._quiet_cached, old._quiet_checked))
                np.testing.assert_array_equal(new.history, np.asarray(old.history).reshape(new.history.shape))
                if not new.armed:
                    new.arm('P2')
                    old.arm('P2')
                position += size
        self.assertGreater(captures, 20)

    def test_invalid_sample_cancels_after_processing_earlier_samples(self):
        c, t, force, acceleration, _ = stream(5)
        force = force.copy()
        force[400] = np.nan
        for capture in (ImpactCapture(c), ReferenceCapture(c)):
            capture.arm('P1')
            with self.assertRaisesRegex(ValueError, 'Descontinuidade'):
                capture.feed(t[:600], force[:600], acceleration[:600])
            self.assertIsNone(capture.last_time)
            self.assertEqual(len(capture.history), 0)

    def test_growing_record_accepts_array_view(self):
        record = GrowingRecord()
        rows = np.arange(30.).reshape(10, 3)
        np.testing.assert_array_equal(record.update(rows[:4]), rows[:4])
        np.testing.assert_array_equal(record.update(rows), rows)


class WorkerHelperTests(unittest.TestCase):
    def test_drain_limits_batch(self):
        events = queue.Queue()
        for i in range(5):
            events.put(i)
        self.assertEqual(list(drain(events, 3)), [0, 1, 2])
        self.assertEqual(list(drain(events, 10)), [3, 4])

    def test_device_shutdown_stops_then_closes(self):
        calls = []
        class Owner:
            controller = type('C', (), {'stop': lambda self: calls.append('stop')})()
            backend = type('B', (), {'disconnect': lambda self: calls.append('disconnect')})()
            def close(self):
                calls.append('close')
        owner = Owner()
        action, done = device_shutdown(owner)
        action()
        done(None)
        self.assertEqual(calls, ['stop', 'disconnect', 'close'])
        self.assertIsNone(owner.backend)


if __name__ == '__main__':
    unittest.main()
