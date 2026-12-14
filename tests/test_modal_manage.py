"""Batch decisions, deletion and treatment changes on a saved modal session."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from ads1800_app.modal import ModalConfig, ModalSession, ensemble, hit_spectra


def config(**values):
    return ModalConfig(**dict(dict(sample_rate=1000, bandpass_enabled=False, duration=.2, pretrigger=.02,
                                   force_width=.01, force_window='Retangular', response_window='Retangular',
                                   additional_accelerometers=[dict(name='A2', channel=2, position=[.8, .25],
                                                                   factor=1, limits=[-100, 100])]), **values))


def hit(c, gain=2., seed=0):
    rng = np.random.default_rng(seed)
    data = np.zeros((c.n, 4))
    data[:, 0] = np.arange(c.n)/c.sample_rate
    data[c.pre:c.pre+3, 1] = [10, 20, 10]
    t = np.arange(c.n-c.pre)/c.sample_rate
    response = np.convolve(data[:, 1], np.exp(-30*t)*np.sin(2*np.pi*80*t))[:c.n]
    data[:, 2] = gain*response+rng.normal(0, 1e-3, c.n)
    data[:, 3] = -response+rng.normal(0, 1e-3, c.n)
    return data


class SessionManagementTests(unittest.TestCase):
    def session(self, folder, c=None, count=3):
        c = c or config()
        session = ModalSession(Path(folder)/'run', c)
        for i in range(count):
            record, _ = session.capture('P1', hit(c, seed=i))
            session.review(record, True)
        return session

    def test_batch_status_disable_and_reload(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            session.set_status(session.records[:2], 'desabilitada')
            self.assertEqual([r['status'] for r in session.records], ['desabilitada', 'desabilitada', 'aceita'])
            self.assertEqual([len(session.hits('P1', i)) for i in range(2)], [1, 1])
            restored = ModalSession.load(session.directory)
            self.assertEqual(restored.records[0]['status'], 'desabilitada')
            frf = np.loadtxt(session.directory/'frf_ponto_1.csv', delimiter=';', skiprows=1)
            self.assertTrue(np.isnan(frf[:, 5]).all())  # one hit left: no coherence
            restored.set_status(restored.records, 'aceita')
            self.assertEqual(len(restored.hits('P1')), 3)
            with self.assertRaises(ValueError):
                restored.set_status(restored.records, 'pendente')
            with self.assertRaises(ValueError):
                restored.set_status([dict(restored.records[0])], 'aceita')

    def test_delete_moves_files_and_updates_averages(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            removed = session.records[1:]
            session.delete(removed)
            self.assertEqual(len(session.records), 1)
            for record in removed:
                self.assertFalse((session.directory/record['file']).exists())
                self.assertTrue((session.directory/'excluidas'/record['file']).exists())
            manifest = json.loads((session.directory/'session.json').read_text(encoding='utf-8'))
            self.assertEqual(len(manifest['records']), 1)
            self.assertEqual(len(manifest['acquisition']['deleted_captures']), 2)
            self.assertEqual(len(ModalSession.load(session.directory).hits('P1')), 1)

    def test_update_processing_recomputes_spectra_and_alerts(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            statuses = [r['status'] for r in session.records]
            files = [r['file'] for r in session.records]
            session.update_processing(bandpass_enabled=True, low_cut=5, high_cut=300,
                                      response_window='Exponencial', exponential_end=.05,
                                      force_window='Força', force_width=.005, averages=4)
            c = session.config
            self.assertTrue(c.bandpass_enabled)
            self.assertEqual(c.averages, 4)
            self.assertEqual([r['status'] for r in session.records], statuses)
            for old in files:
                self.assertFalse((session.directory/old).exists())
            with np.load(session.directory/session.records[0]['file']) as saved:
                F, A, _, _ = hit_spectra(c, saved['force_N'], saved['acceleration_m_s2'])
                np.testing.assert_allclose(saved['F'], F)
                np.testing.assert_allclose(saved['A'], A)
                _, A2, _, _ = hit_spectra(c.for_sensor(1), saved['force_N'], saved['accelerations_m_s2'][:, 1])
                np.testing.assert_allclose(saved['responses_A'][1], A2)
            freq, h1, _ = ensemble(c, session.hits('P1'))
            self.assertTrue(np.isnan(h1[freq > 300]).all())
            restored = ModalSession.load(session.directory)
            self.assertEqual(restored.config.exponential_end, .05)
            self.assertEqual(len(restored.metadata['processing_changes']), 1)
            # A narrow force window now leaves part of the force outside it.
            session.update_processing(force_width=.001)
            self.assertTrue(any('fora da janela' in issue for issue in session.records[0]['issues']))

    def test_invalid_processing_change_keeps_session(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.session(folder)
            before = [dict(r) for r in session.records]
            with self.assertRaises(ValueError):
                session.update_processing(bandpass_enabled=True, high_cut=600)  # above Nyquist
            with self.assertRaises(ValueError):
                session.update_processing(duration=1)  # acquisition, not treatment
            self.assertEqual(session.records, before)
            self.assertEqual(len(list(session.directory.glob('impacto_*.npz'))), 3)


if __name__ == '__main__':
    unittest.main()
