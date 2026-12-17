"""Assistant result saved with the configuration; points chosen for post-processing;
pausing the hammer assistant."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import json
import tempfile
import time
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PyQt6.QtWidgets import QApplication

from ads1800_app.modal import ModalConfig, ModalSession
from ads1800_app.modal_post import PostSettings, prepare_data
from ads1800_app.modal_setup import (SavedSetup, SetupRecommendation, load_configuration, save_configuration)
from ads1800_app.ui.modal import ModalApp, SETUP_KEYS
from ads1800_app.ui.modal_setup import ModalSetupDialog
from test_modal_post import raw_session
from test_modal_setup_ui import FastModalBackend


def confirmed_report(config):
    return dict(schema=1, validated=True, settings={}, available_sample_rates=[config.sample_rate],
                noise=None, confirmation_noise=None,
                recommendation=json.loads(json.dumps(asdict(SetupRecommendation(config, [], ['aviso'], [], {'peak_N': 50.0})))),
                pilot_records=[], confirmation_records=[])


class FakeStudy(SavedSetup):
    """A confirmed study as the assistant leaves it (with signals to save)."""
    def save(self, directory):
        super().save(directory)
        np.savez_compressed(Path(directory)/'exploracao_001.npz', data=np.ones((4, 3)))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, condition, timeout=20):
        deadline = time.monotonic()+timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(condition())


class SavedConfigurationTests(Base):
    def test_file_keeps_values_without_fields_and_old_files_still_load(self):
        with tempfile.TemporaryDirectory() as folder:
            c = ModalConfig(trigger_offset=.3, rearm_noise_limits=(.02,), quiet_duration=.5,
                            analysis_band=(5., 400.), double_hit_gap=.04)
            path = Path(folder)/'modal.json'
            self.assertIsNone(save_configuration(path, c))
            loaded, saved, warning = load_configuration(path)
            for key in ('trigger_offset', 'quiet_duration', 'double_hit_gap'):
                self.assertEqual(getattr(loaded, key), getattr(c, key))
            self.assertEqual(tuple(loaded.rearm_noise_limits), (.02,))
            self.assertEqual(tuple(loaded.analysis_band), (5., 400.))
            self.assertIsNone(saved)
            self.assertEqual(warning, '')
            # Earlier files: plain configuration, no assistant key.
            old = Path(folder)/'antigo.json'
            old.write_text(json.dumps(asdict(ModalConfig())), encoding='utf-8')
            self.assertIsNone(load_configuration(old)[1])

    def test_assistant_result_round_trip_and_copy_into_test(self):
        with tempfile.TemporaryDirectory() as folder:
            c = ModalConfig(threshold=12.5, trigger_offset=.1)
            study = FakeStudy(confirmed_report(c))
            path = Path(folder)/'modal.json'
            data_folder = save_configuration(path, c, study)
            self.assertTrue((data_folder/'exploracao_001.npz').exists())
            self.assertIn('assistente', json.loads(path.read_text(encoding='utf-8')))
            loaded, saved, _ = load_configuration(path)
            self.assertIsInstance(saved, SavedSetup)
            self.assertTrue(saved.matches(loaded, SETUP_KEYS))
            self.assertEqual(saved.recommendation.warnings, ['aviso'])
            target = Path(folder)/'ensaio'/'configuracao'
            saved.save(target)
            self.assertTrue((target/'exploracao_001.npz').exists())
            report = json.loads((target/'configuracao.json').read_text(encoding='utf-8'))
            self.assertTrue(report['loaded_from_file']['signals_copied'])
            # Saving again replaces the signal folder instead of failing.
            save_configuration(path, c, study)
            # A broken or unconfirmed assistant section is ignored with a warning.
            payload = json.loads(path.read_text(encoding='utf-8'))
            payload['assistente']['validated'] = False
            path.write_text(json.dumps(payload), encoding='utf-8')
            loaded, saved, warning = load_configuration(path)
            self.assertIsNone(saved)
            self.assertIn('ignorado', warning)

    def test_window_saves_loads_and_uses_confirmed_values(self):
        with patch('ads1800_app.ui.modal.ModalSimulatorBackend', FastModalBackend), tempfile.TemporaryDirectory() as folder:
            window = ModalApp()
            errors = []
            window.error = errors.append
            try:
                window.connect_device()
                self.wait(lambda: not window.busy)
                form = window.read_config(True)
                confirmed = replace(form, threshold=form.threshold+.123456, trigger_offset=.25,
                                    rearm_noise_limits=(.015,), quiet_duration=.3, analysis_band=(5., 300.))
                window.setup_study = FakeStudy(confirmed_report(confirmed))
                window.setup_form_signature = window.setup_signature(form)
                path = Path(folder)/'modal.json'
                with patch('ads1800_app.ui.modal.QFileDialog.getSaveFileName', return_value=(str(path), '')):
                    window.save_config()
                self.assertFalse(errors, errors)
                self.assertIn('assistente', window.setup_status.text())

                other = ModalApp()
                other.error = errors.append
                try:
                    other.connect_device()
                    self.wait(lambda: not other.busy)
                    with patch('ads1800_app.ui.modal.QFileDialog.getOpenFileName', return_value=(str(path), '')):
                        other.load_config()
                    self.assertFalse(errors, errors)
                    self.assertIsInstance(other.setup_study, SavedSetup)
                    self.assertIn('carregada de arquivo', other.setup_status.text())
                    c = other.read_config(True)
                    for key in ('threshold', 'trigger_offset', 'quiet_duration'):
                        self.assertEqual(getattr(c, key), getattr(confirmed, key))
                    self.assertEqual(tuple(c.rearm_noise_limits), (.015,))
                    with patch('ads1800_app.ui.modal.QFileDialog.getExistingDirectory', return_value=folder):
                        other.start()
                    self.wait(lambda: other.session is not None and not other.busy)
                    self.assertFalse(errors, errors)
                    saved_report = other.session.metadata['modal_setup']
                    self.assertTrue(saved_report['loaded_from_file']['signals_copied'])
                    self.assertTrue((other.session.directory/'configuracao'/'exploracao_001.npz').exists())
                    self.assertEqual(other.session.config.quiet_duration, .3)
                    # Editing an acquisition value goes back to manual values from the form.
                    other.fields['threshold'].setValue(other.fields['threshold'].value()+1)
                    self.assertNotEqual(other.read_config(True).trigger_offset, .25)
                finally:
                    self.wait(lambda: not other.busy)
                    if other.controller and other.controller.running:
                        other.work(other.controller.stop, lambda _: None)
                        self.wait(lambda: not other.busy)
                    other.release_session()
            finally:
                window.release_session()


class PostPointSelectionTests(Base):
    def test_excluded_points_leave_fit_but_not_coherence_diagnostic(self):
        with tempfile.TemporaryDirectory() as folder:
            session = raw_session(folder)
            data = prepare_data(session, PostSettings(fmin=20, fmax=115, excluded_points=('P2',)), 0)
            self.assertEqual(data.point_ids, ['P1', 'P3'])
            self.assertIn('P2: excluído pelo usuário.', data.warnings)
            with self.assertRaises(ValueError):
                PostSettings(excluded_points=(2,)).validate(1000)

    def test_panel_choice_is_saved_with_the_test_and_used_by_the_fit(self):
        with tempfile.TemporaryDirectory() as folder:
            session = raw_session(folder)
            window = ModalApp()
            errors = []
            window.error = errors.append
            try:
                with patch('ads1800_app.ui.modal.QFileDialog.getExistingDirectory', return_value=str(session.directory)):
                    window.open_session()
                post = window.post
                self.assertEqual(post.point_list.count(), 3)
                self.assertEqual(post.point_list.item(0).text(), 'P1 (2)')
                post.point_list.item(1).setCheckState(post.point_list.item(1).checkState().__class__.Unchecked)
                self.assertEqual(post.excluded_points(), ('P2',))
                self.assertEqual(post.view.excluded, {'P2'})
                post.fields['fmin'].setValue(20)
                post.fields['fmax'].setValue(115)
                post.fields['max_modes'].setValue(2)
                post.compute()
                self.wait(lambda: not window.busy)
                self.assertFalse(errors, errors)
                self.assertNotIn('P2', post.result['point_ids'])
                self.assertEqual(post.result['excluded_points'], ['P2'])
                window.release_session()
                self.assertEqual(json.loads((session.directory/'session.json').read_text(encoding='utf-8'))
                                 ['acquisition']['post_excluded_points'], ['P2'])
                reopened = ModalApp()
                try:
                    with patch('ads1800_app.ui.modal.QFileDialog.getExistingDirectory', return_value=str(session.directory)):
                        reopened.open_session()
                    self.assertEqual(reopened.post.excluded_points(), ('P2',))
                    reopened.post.check_all_points(True)
                    self.assertEqual(reopened.post.excluded_points(), ())
                finally:
                    reopened.release_session()
            finally:
                window.release_session()


class PauseTests(Base):
    def test_pause_keeps_hits_criteria_reevaluated_and_continue(self):
        with patch('ads1800_app.ui.modal.ModalSimulatorBackend', FastModalBackend):
            window = ModalApp()
            window.error = lambda exc: None
            dialog = None
            try:
                window.connect_device()
                self.wait(lambda: not window.busy)
                dialog = ModalSetupDialog(window.backend, window.read_config(True, for_setup=True), window.channels,
                                          [float(window.rate.itemText(i)) for i in range(window.rate.count())], window)
                dialog.show()
                self.wait(lambda: dialog.study and len(dialog.study.confirmations) >= 1 and dialog.phase == 'second'
                          and not dialog.busy)
                self.assertTrue(dialog.pause_button.isEnabled())
                dialog.toggle_pause()
                self.assertEqual(dialog.phase, 'paused')
                self.wait(lambda: not dialog.busy and not dialog.controller.running)
                kept = list(dialog.study.confirmations)
                self.assertEqual(dialog.pause_button.text(), 'Continuar')
                self.assertTrue(dialog.hits.isEnabled())
                self.assertTrue(dialog.force_window.isEnabled())
                dialog.hits.setValue(5)
                self.wait(lambda: not dialog.evaluation_pending and not dialog.evaluation_timer.isActive() and not dialog.busy)
                self.assertEqual(dialog.study.required_hits, 5)
                self.assertEqual(dialog.phase, 'paused')
                self.assertEqual(dialog.study.confirmations, kept)  # nothing discarded
                dialog.toggle_pause()  # continue the same series
                self.wait(lambda: dialog.study.validated and dialog.phase == 'monitor' and not dialog.busy)
                self.assertTrue(all(any(h is k for h in dialog.study.confirmations) for k in kept))
                self.assertEqual(len(dialog.study.series), 5)
                # After finishing, requiring more hits allows continuing without a new series.
                dialog.hits.setValue(6)
                self.wait(lambda: not dialog.evaluation_pending and not dialog.evaluation_timer.isActive() and not dialog.busy)
                self.assertFalse(dialog.study.validated)
                self.assertEqual(dialog.phase, 'finished')
                self.assertEqual(dialog.pause_button.text(), 'Continuar')
                self.assertFalse(dialog.apply_button.isEnabled())
                dialog.toggle_pause()
                self.wait(lambda: dialog.study.validated and dialog.phase == 'monitor' and not dialog.busy)
                self.assertEqual(len(dialog.study.series), 6)
            finally:
                if dialog:
                    self.wait(lambda: not dialog.busy)
                    dialog.reject()
                    self.wait(lambda: not dialog.timer.isActive())
                window.backend.disconnect() if window.backend else None


if __name__ == '__main__':
    unittest.main()
