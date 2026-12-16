import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from html.parser import HTMLParser
from unittest.mock import patch
import subprocess

from ads1800_app.modal import ModalConfig, ModalSession
from ads1800_app.modal_ema import identify_ema
from ads1800_app.modal_post import PostSettings
from ads1800_app.modal_report import generate_report
from ads1800_app.modal_report_runner import generate_report_isolated
from test_modal_post import analytic_data
from test_modal_mimo import mimo_data


class ReportTests(unittest.TestCase):
    def test_subprocess_report_and_failed_renderer_preserve_existing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            session = SimpleNamespace(config=ModalConfig(), metadata={}, records=[], directory=Path(folder))
            result = identify_ema(analytic_data(), PostSettings(fmin=20, fmax=115), [40, 85], order=8)
            target = Path(folder)/'report.html'
            generate_report_isolated(session, result, target)
            original = target.read_bytes()
            self.assertIn(b'<svg', original)
            with patch('ads1800_app.modal_report_runner.subprocess.run', return_value=subprocess.CompletedProcess([], 139, '', 'Falha nativa simulada')):
                with self.assertRaisesRegex(RuntimeError, 'Falha nativa simulada'):
                    generate_report_isolated(session, result, target)
            self.assertEqual(target.read_bytes(), original)
            with patch('ads1800_app.modal_report.os.replace', side_effect=PermissionError('arquivo bloqueado')):
                with self.assertRaises(PermissionError):
                    generate_report(session, result, target)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(list(Path(folder).glob('.relatorio_*.tmp')), [])

    def test_report_metadata_unknown_dates_temperature_roundtrip_and_escaping(self):
        with tempfile.TemporaryDirectory() as folder:
            c = ModalConfig(ambient_temperature_c=23.7)
            session = ModalSession(Path(folder)/'run', c, dict(mode='<script>teste</script>',
                acquisition_started_at='2026-10-23T14:31:22-03:00'))
            session = ModalSession.load(session.directory)
            self.assertEqual(session.config.ambient_temperature_c, 23.7)
            result = identify_ema(analytic_data(), PostSettings(fmin=20, fmax=115), [40, 85], order=8)
            path = generate_report(session, result, Path(folder)/'report.html')
            text = path.read_text(encoding='utf-8')
            HTMLParser().feed(text)
            for value in ['23.7', '23/10/2026 14:31:22 -0300', 'Amortecimento', 'Coerência', 'Z imaginário', 'P3', '<svg']:
                self.assertIn(value, text)
            self.assertNotIn('<script>', text)
            self.assertIn('&lt;script&gt;', text)
            session.metadata = {}
            session.config.ambient_temperature_c = None
            generate_report(session, result, path)
            text = path.read_text(encoding='utf-8')
            self.assertIn('Não informado', text)
            self.assertNotIn('14:31:22', text)
            with self.assertRaises(ValueError):
                ModalConfig(ambient_temperature_c=float('nan')).validate()

    def test_mimo_report_pairs_outputs_and_figures(self):
        with tempfile.TemporaryDirectory() as folder:
            c = ModalConfig(additional_accelerometers=[dict(name='A2', channel=2, position=[.8, .25], factor=1)])
            session = SimpleNamespace(config=c, metadata={}, records=[], directory=Path(folder))
            result = identify_ema(mimo_data(), PostSettings(fmin=20, fmax=115), [40, 85], order=8)
            path = generate_report(session, result, Path(folder)/'mimo.html', 'MIMO')
            text = path.read_text(encoding='utf-8')
            self.assertIn('A2 ← P3', text)
            self.assertIn('Z real (saída)', text)
            self.assertIn('Todos os acelerômetros', text)
            # geometry, MAC, stabilization (sdypy-EMA), coherence, mean FRF + coherence, two modes
            self.assertEqual(text.count('<svg'), 7)
            for content in ('Matriz MAC', 'Diagrama de estabilização', 'MPC', 'MPD', 'Média das', 'Batidas por ponto'):
                self.assertIn(content, text)
            numbers = [int(part.split('.')[0]) for part in text.split('<h2>')[1:]]
            self.assertEqual(numbers, list(range(1, len(numbers)+1)))  # numbered without gaps


class FullReportTests(unittest.TestCase):
    def test_history_statistics_through_isolated_runner(self):
        import sys
        sys.path.insert(0, str(Path(__file__).parent))
        from test_modal_post import raw_session
        from ads1800_app.modal_post import prepare_data, fit_modes
        from ads1800_app.modal_report_runner import generate_report_isolated
        with tempfile.TemporaryDirectory() as folder:
            session = raw_session(folder)
            session.update_processing(force_window='Tukey adaptativa', force_width=.02)
            session.delete([session.records[-1]])
            session.set_status([session.records[0]], 'desabilitada')
            settings = PostSettings(fmin=20, fmax=115, min_hits=1)
            result = fit_modes(prepare_data(session, settings), settings, [40, 85])
            path = generate_report_isolated(session, result, Path(folder)/'completo.html')
            text = path.read_text(encoding='utf-8')
            for content in ('Histórico de tratamento e exclusões', 'Força → Tukey adaptativa', 'excluída(s)',
                            'Batidas por ponto', 'Desabilitadas', 'Matriz MAC', 'MPC'):
                self.assertIn(content, text)
            self.assertNotIn('Diagrama de estabilização', text)  # own engine: no LSCF diagram
