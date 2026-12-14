"""UI: batch review, treatment changes, coherence tab and log frequency axis."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PyQt6.QtWidgets import QApplication, QMessageBox

from ads1800_app.ui.modal import ModalApp
from ads1800_app.ui.modal_review import apply_processing, batch_action, selected_records
from ads1800_app.ui.plots import ChannelCanvas
from test_modal_post import raw_session


class ManageUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate):
        deadline = time.monotonic()+20
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(predicate())

    def open(self, folder):
        session = raw_session(folder)
        window = ModalApp()
        self.errors = []
        window.error = self.errors.append
        window.show()
        with patch('ads1800_app.ui.modal.QFileDialog.getExistingDirectory', return_value=str(session.directory)):
            window.open_session()
        return window

    def select(self, window, rows):
        window.history.clearSelection()
        model = window.history.selectionModel()
        for row in rows:
            model.select(window.history.model().index(row, 0), model.SelectionFlag.Select | model.SelectionFlag.Rows)
        self.app.processEvents()

    def test_multi_select_disable_accept_delete(self):
        with tempfile.TemporaryDirectory() as folder:
            window = self.open(folder)
            try:
                session = window.session
                self.assertEqual(window.history.rowCount(), 6)
                self.select(window, [0, 2, 4])
                self.assertEqual(len(selected_records(window)), 3)
                self.assertTrue(window.batch_buttons['desabilitada'].isEnabled())
                batch_action(window, 'desabilitada')
                self.assertEqual([r['status'] for r in session.records[::2]], ['desabilitada']*3)
                self.assertEqual(len(session.hits('P1')), 1)
                self.assertEqual(window.history.item(0, 1).text(), 'desabilitada')
                self.assertEqual(len(selected_records(window)), 3)  # selection kept after refresh
                batch_action(window, 'aceita')
                self.assertEqual(len(session.hits('P1')), 2)
                window.point.setCurrentText('P2')
                batch_action(window, 'ponto')
                self.assertEqual({r['point'] for r in selected_records(window)}, {'P2'})
                with patch('ads1800_app.ui.modal_review.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
                    batch_action(window, 'excluir')
                self.assertEqual(window.history.rowCount(), 4)
                self.assertEqual(len(list((session.directory/'excluidas').glob('*.npz'))), 2)
                self.assertEqual(session.hits('P2'), [])
                with patch('ads1800_app.ui.modal_review.QMessageBox.question', return_value=QMessageBox.StandardButton.No):
                    self.select(window, [0])
                    batch_action(window, 'excluir')
                self.assertEqual(window.history.rowCount(), 4)
                self.assertFalse(self.errors, self.errors)
            finally:
                window.close()

    def test_processing_change_on_open_session_and_coherence_tab(self):
        with tempfile.TemporaryDirectory() as folder:
            window = self.open(folder)
            try:
                session = window.session
                self.assertTrue(window.processing_button.isEnabled())
                apply_processing(window, dict(bandpass_enabled=True, low_cut=5, high_cut=300, force_window='Força',
                                              force_width=.02, response_window='Exponencial', exponential_end=.05,
                                              averages=3))
                self.wait(lambda: not window.busy)
                self.assertFalse(self.errors, self.errors)
                self.assertTrue(session.config.bandpass_enabled)
                self.assertEqual(session.config.averages, 3)
                self.assertIn('Tratamento atualizado', window.status.text())
                self.assertLessEqual(max(window.plots['frf'].times), 300)
                apply_processing(window, dict(bandpass_enabled=True, low_cut=5, high_cut=5000))  # > Nyquist
                self.assertEqual(len(self.errors), 1)
                self.errors.clear()
                post = window.post
                post.fields['fmin'].setValue(20)
                post.fields['fmax'].setValue(115)
                page = post.coherence
                page.compute()
                self.wait(lambda: not window.busy)
                self.assertEqual(page.table.rowCount(), 4)  # mean + 3 points
                self.assertEqual(page.table.item(1, 1).text(), '2')
                self.assertGreater(len(page.canvas.values), 10)
                self.assertEqual(len(page.canvas.background), 2)
                post.fields['min_coherence'].setValue(.5)  # reanalyse, keep data
                self.assertIsNotNone(page.data)
                self.assertEqual(page.canvas.threshold, .5)
                post.fields['max_modes'].setValue(2)
                post.compute()
                self.wait(lambda: not window.busy)
                self.assertFalse(self.errors, self.errors)
                self.assertEqual(len(page.canvas.frequency_markers), len(post.result['modes']))
                self.assertIn('ajuste', page.origin.text())
                self.assertEqual(len(page.rows[0]['at_modes']), len(post.result['modes']))
                path = Path(folder)/'coerencias.csv'
                with patch('ads1800_app.ui.modal_coherence_view.QFileDialog.getSaveFileName', return_value=(str(path), '')):
                    page.export()
                table = np.loadtxt(path, delimiter=';', skiprows=1)
                self.assertEqual(table.shape[1], 1+len(post.result['point_ids']))
                # Changing hits makes the fit coherences stale.
                self.select(window, [0])
                batch_action(window, 'rejeitada')
                self.assertIsNone(page.data)
            finally:
                window.close()


class LogAxisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_log_axis_mapping_and_ticks(self):
        canvas = ChannelCanvas('#000')
        canvas.resize(600, 300)
        canvas.x_label = 'Frequência [Hz]'
        canvas.x_range = (1, 1000)
        canvas.log_x = True
        rect = canvas.plot_rect()
        self.assertAlmostEqual(canvas.x_to_px(1, rect), rect.left())
        self.assertAlmostEqual(canvas.x_to_px(1000, rect), rect.left()+rect.width())
        self.assertAlmostEqual(canvas.x_to_px(10, rect), rect.left()+rect.width()/3)
        self.assertAlmostEqual(canvas.px_to_x(canvas.x_to_px(37, rect), rect), 37)
        self.assertIn(100, canvas.x_ticks(rect))
        canvas.times = np.linspace(0, 1000, 2001)
        canvas.values = np.sin(canvas.times)
        canvas.grab()  # paints with a zero bin without failing
        canvas.x_range = (0, 1000)  # zero lower bound falls back to linear
        self.assertAlmostEqual(canvas.x_to_px(500, rect), rect.left()+rect.width()/2)


if __name__ == '__main__':
    unittest.main()
