"""Standalone modal test application using the current ADS1800 backend."""
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
import json
import queue
import sys
import uuid

import numpy as np
from PyQt6.QtCore import QPointF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QTabWidget, QTextEdit,
    QVBoxLayout, QWidget, QSplitter, QTableWidget, QTableWidgetItem, QDialog, QDialogButtonBox)

from ads1800_app.backends.lynx import LynxBackend
from ads1800_app.backends.modal_simulator import ModalSimulatorBackend
from ads1800_app.config import ADS1800_SAMPLE_RATES, ExperimentConfig
from ads1800_app.controller import AcquisitionController
from ads1800_app.modal import (ModalConfig, ImpactCapture, ModalSession, frf_estimates, processed_signals,
                               acceleration_psd, reliable_phase_bins, windows)
from ads1800_app.monitor_signal import StreamingBandpass
from ads1800_app.ui.workers import device_shutdown, drain, start_worker
from ads1800_app.ui.plots import ChannelCanvas, link_zoom, DisplayBuffer
from ads1800_app.ui.modal_post import PostPanel
from ads1800_app.ui.frf_view import FRF_VIEWS, MAGNITUDE_SCALES, frf_components, log10_positive
from ads1800_app.ui.axis_controls import Y_LOG_SCALES, axis_combo, frequency_combo, plot_header
from ads1800_app.ui.modal_sensors import SensorTable
from ads1800_app.ui.modal_setup import ModalSetupDialog
from ads1800_app.modal_setup import load_configuration, save_configuration
from ads1800_app.ui.modal_navigation import ModalNavigation
from ads1800_app.ui.modal_configuration import build_settings, populate_channel_info
from ads1800_app.ui.modal_style import modal_font
from ads1800_app.ui import sounds
from ads1800_app.ui.modal_review import (build_history_actions, configure_processing, fill_history,
                                         refresh_actions)

OVERLAY_COLORS = {'H2': '#ea580c', 'Hv': '#0891b2'}  # H1 is the canvas green
WINDOWED_COLOR = '#ea580c'


def normalized_percent(freq, amplitude, maximum_frequency=None):
    """Display-only copy of a spectrum as % of its largest value in the shown band."""
    amplitude = np.asarray(amplitude, float)
    shown = np.isfinite(amplitude) if maximum_frequency is None else np.isfinite(amplitude) & (np.asarray(freq) <= maximum_frequency)
    peak = float(np.max(amplitude[shown])) if np.any(shown) else 0.
    return amplitude/peak*100 if peak > 0 else np.full_like(amplitude, np.nan)


# Acquisition values edited in the form and determined by the assistant.
SETUP_FORM_KEYS = ('sample_rate', 'duration', 'pretrigger', 'threshold', 'polarity', 'force_window',
                   'response_window', 'force_width', 'exponential_end', 'bandpass_enabled', 'low_cut',
                   'high_cut', 'force_channel', 'response_channel', 'force_factor', 'response_factor')
# Values without widgets, supplied by the confirmed assistant study.
SETUP_HIDDEN_KEYS = ('double_hit_gap', 'analysis_band', 'trigger_offset', 'rearm_noise_limits', 'quiet_duration')
SETUP_KEYS = SETUP_FORM_KEYS+SETUP_HIDDEN_KEYS


class Geometry(QWidget):
    def __init__(self):
        super().__init__()
        self.config = ModalConfig()
        self.selected = 'P1'
        self.setMinimumSize(280, 180)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor('#f8fafc'))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.config
        xy = np.asarray([*c.outline, *[v[1:] for v in c.points], *[s['position'] for s in c.sensors]], float)
        low, high = xy.min(axis=0), xy.max(axis=0)
        span = np.maximum(high-low, 1e-6)
        scale = min((self.width()-70)/span[0], (self.height()-65)/span[1])
        def pos(v):
            return QPointF(35+(v[0]-low[0])*scale, self.height()-35-(v[1]-low[1])*scale)
        p.setPen(QPen(QColor('#64748b'), 2))
        p.setBrush(QColor('#e2e8f0'))
        p.drawPolygon(QPolygonF([pos(v) for v in c.outline]))
        for name, x, y in c.points:
            point = pos([x, y])
            p.setBrush(QColor('#f97316' if name == self.selected else '#2563eb'))
            p.drawEllipse(point, 5, 5)
            p.drawText(point+QPointF(7, -7), name)
        for sensor in c.sensors:
            point = pos(sensor['position'])
            p.setPen(QPen(QColor('#16a34a'), 3))
            p.drawLine(point+QPointF(-7, -7), point+QPointF(7, 7))
            p.drawLine(point+QPointF(-7, 7), point+QPointF(7, -7))
            p.drawText(point+QPointF(9, 17), sensor['name']+' fixo')
        p.drawText(8, 17, 'Plano XY [m] · força e aceleração em +Z')


class ModalApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setFont(modal_font())
        self.setWindowTitle('Análise modal — Roving hammer | ADS 1800')
        self.resize(1440, 940)
        self.backend = self.controller = self.capture = self.session = None
        self.pending = None
        self.setup_study = None
        self.setup_form_signature = None
        self.loaded_values = None  # (form signature, values) of the last loaded file
        self.ready_announced = False
        self.channels = []
        self.busy = False
        self.events = queue.Queue(maxsize=300)
        self.live = DisplayBuffer(2)
        self.live_filter = None
        self.lost = 0
        self.tabs = ModalNavigation()
        self.setCentralWidget(self.tabs)
        self.make_settings()
        self.make_acquisition()
        self.post = PostPanel(self)
        self.tabs.addTab(self.post, 'Pós-processamento')
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.process)
        self.timer.start(40)
        self.refresh()

    def button(self, text, callback, layout):
        button = QPushButton(text)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def number(self, default, low, high, decimals=4):
        box = QDoubleSpinBox()
        box.setDecimals(decimals)
        box.setRange(low, high)
        box.setValue(default)
        return box

    def make_settings(self):
        build_settings(self, Geometry)

    def update_block_summary(self, *_):
        try:
            rate = float(self.rate.currentText())
            n = round(rate*self.fields['duration'].value())
            self.block_summary.setText(f'{n} amostras · Δf {rate/max(1, n):.4g} Hz')
        except ValueError:
            self.block_summary.setText('Selecione uma taxa disponível.')

    def clear_setup(self):
        self.setup_study = None
        self.setup_form_signature = None
        self.setup_status.setText('Configuração manual. O próximo ensaio usará os parâmetros dos campos acima.')

    @staticmethod
    def setup_signature(config):
        """Acquisition values shown in the form that the assistant determined.

        Geometry, target averages and temperature are not part of it: editing
        them after applying the assistant keeps the confirmed acquisition.
        """
        values = {key: getattr(config, key) for key in SETUP_FORM_KEYS}
        values['sensors'] = [(s['name'], s['channel'], s['factor']) for s in config.additional_accelerometers]
        return json.dumps(values, sort_keys=True)

    def configure_by_impacts(self):
        try:
            config = self.read_config(True, for_setup=True)
            rates = [float(self.rate.itemText(i)) for i in range(self.rate.count())]
            dialog = ModalSetupDialog(self.backend, config, self.channels, rates, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            study = dialog.study
            c = study.recommendation.config
            self.clear_setup()
            self.loaded_values = None
            for key, widget in self.fields.items():
                if isinstance(widget, QComboBox):
                    widget.setCurrentText(getattr(c, key))
                else:
                    widget.setValue(getattr(c, key))
            self.rate.setCurrentText(f'{c.sample_rate:g}')
            self.bandpass.setChecked(c.bandpass_enabled)
            self.setup_form_signature = self.setup_signature(self.read_config(True))
            self.setup_study = study
            self.config_tabs.setCurrentIndex(2)
            self.update_block_summary()
            self.setup_status.setText(f'Configuração confirmada: {c.sample_rate:g} Hz · {c.duration:.4g} s · '
                                      f'{c.n} amostras · Δf {c.sample_rate/c.n:.4g} Hz. '
                                      'Diagnóstico e batidas exploratórias serão salvos com o próximo ensaio.')
        except Exception as exc:
            self.error(exc)

    def make_acquisition(self):
        widget = QWidget()
        self.tabs.addTab(widget, 'Monitor de impactos')
        layout = QVBoxLayout(widget)
        row = QHBoxLayout()
        self.point = QComboBox()
        self.point.currentTextChanged.connect(self.point_changed)
        row.addWidget(QLabel('Ponto da batida:'))
        row.addWidget(self.point)
        self.arm_button = self.button('Armar trigger', self.arm, row)
        self.cancel_button = self.button('Cancelar espera', self.cancel, row)
        self.accept_button = self.button('Aceitar batida', lambda: self.review(True), row)
        self.reject_button = self.button('Rejeitar batida', lambda: self.review(False), row)
        self.stop_button = self.button('Parar aquisição', self.stop, row)
        layout.addLayout(row)
        self.automatic = QCheckBox('Modo automático: aceitar batidas sem alerta, avisar por som e avançar de ponto')
        self.automatic.setChecked(True)
        self.automatic.setToolTip('Sem alerta: salva e aceita (dois tons). Com alerta: salva como rejeitada (tom grave) '
                                  'e espera repetir. Meta do ponto atingida: três tons e próximo ponto. '
                                  'Todos os pontos: sequência longa e fim do ensaio.')
        self.automatic.toggled.connect(self.automatic_toggled)
        layout.addWidget(self.automatic)
        self.status = QLabel('Inicie um ensaio na configuração.')
        view_row = QHBoxLayout()
        view_row.addWidget(QLabel('Visualização da FRF:'))
        self.frf_view = QComboBox()
        self.frf_view.addItems(FRF_VIEWS)
        view_row.addWidget(self.frf_view)
        view_row.addWidget(QLabel('Estimador:'))
        self.estimator = QComboBox()
        self.estimator.addItems(['H1', 'H2', 'Hv', 'H1 e H2', 'H1, H2 e Hv'])
        self.estimator.setToolTip('H1 = Sfa/Sff (padrão em impacto; menos sensível a ruído na resposta). '
                                  'H2 = Saa/Saf (menos sensível a ruído na força). Hv = √(H1·H2) (ruído nos dois canais). '
                                  'H1/H2 = coerência: onde as curvas se afastam, a coerência é baixa.')
        self.estimator.currentIndexChanged.connect(self.change_frf_view)
        view_row.addWidget(self.estimator)
        view_row.addWidget(QLabel('Acelerômetro:'))
        self.sensor = QComboBox()
        self.sensor.addItem('A1')
        self.sensor.currentIndexChanged.connect(self.sensor_changed)
        view_row.addWidget(self.sensor)
        view_row.addStretch()
        layout.addLayout(view_row)
        frf_row = QHBoxLayout()
        frf_row.addStretch()
        self.trigger_button = self.button('Configurar trigger…', self.configure_trigger, frf_row)
        self.processing_button = self.button('Tratamento dos sinais…', lambda: configure_processing(self), frf_row)
        self.processing_button.setToolTip('Filtro, janelas e meta de médias; reprocessa as batidas já salvas. '
                                           'Durante a aquisição, cancele a espera do trigger antes.')
        self.leave_button = self.button('Sair do ensaio', self.leave_session, frf_row)
        layout.addLayout(frf_row)
        self.status.setWordWrap(True)
        self.status.setMaximumHeight(55)
        layout.addWidget(self.status)
        splitter = QSplitter()
        left = QWidget()
        left.setMaximumWidth(450)
        side = QVBoxLayout(left)
        self.geometry = Geometry()
        side.addWidget(self.geometry)
        self.progress = QLabel('0 batidas')
        side.addWidget(self.progress)
        self.history = QTableWidget(0, 4)
        self.history.setHorizontalHeaderLabels(['Ponto', 'Estado', 'Pico [N]', 'Qualidade'])
        self.history.horizontalHeader().setStretchLastSection(True)
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history.cellClicked.connect(self.inspect)
        side.addWidget(self.history)
        build_history_actions(self, side)
        self.folder = QLabel('Os sinais de cada batida serão salvos automaticamente.')
        self.folder.setWordWrap(True)
        self.folder.setMinimumWidth(0)
        self.folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(self.folder)
        self.button('Exportar sinais da batida selecionada…', self.export_hit, side)
        splitter.addWidget(left)
        right = QWidget()
        plots = QGridLayout(right)
        self.plots = {}
        self.plot_labels = {}
        # Each spectral plot chooses its own axes: frequency linear/log; FFT and
        # PSD amplitude linear/log (decades); FRF magnitude linear/dB.
        self.axis_x = {key: frequency_combo(self.change_frf_view)
                       for key in ('frf', 'phase', 'fft_force', 'coherence', 'fft_acceleration')}
        self.axis_y = {key: axis_combo(Y_LOG_SCALES, tip) for key, tip in [
            ('fft_force', 'Amplitude da FFT da força: linear ou logarítmica (décadas).'),
            ('fft_acceleration', 'PSD da aceleração: linear ou logarítmica (décadas).')]}
        self.axis_y['frf'] = axis_combo(MAGNITUDE_SCALES, 'Módulo da FRF: linear ou dB (20·log10, ref. 1 (m/s²)/N). '
                                                          'Partes real e imaginária ficam lineares.')
        for combo in self.axis_y.values():
            combo.currentIndexChanged.connect(self.change_frf_view)
        self.magnitude_scale = self.axis_y['frf']
        self.zoom_buttons = {}
        self.force_normalized = QCheckBox('Normalizada (%)')
        self.force_normalized.setToolTip('Exibe a FFT da força em % do maior valor na faixa mostrada (100% = máximo). '
                                         'Apenas visualização: cálculos, FRFs e arquivos usam a força em N.')
        self.force_normalized.toggled.connect(self.change_frf_view)
        for index, (key, label) in enumerate([
            ('force', 'Força [N] × tempo [s]'), ('frf', 'FRF H1 — módulo [(m/s²)/N] × Hz'),
            ('acceleration', 'Aceleração [m/s²] × tempo [s]'), ('phase', 'FRF H1 — fase [graus] × Hz'),
            ('fft_force', 'FFT da força [N]'), ('coherence', 'Coerência (≥2 batidas aceitas) × Hz'),
            ('fft_acceleration', 'PSD da aceleração — [(m/s²)²/Hz] × Hz')]):
            panel = QWidget()
            box = QVBoxLayout(panel)
            box.setContentsMargins(0, 0, 0, 0)
            self.plot_labels[key] = QLabel(label)
            extra = self.force_normalized if key == 'fft_force' else None
            if key in ('force', 'acceleration'):
                extra = QPushButton('Restaurar zoom')
                extra.setToolTip('Volta a mostrar o registro inteiro (também: duplo clique no gráfico).')
                extra.setEnabled(False)
                extra.clicked.connect(self.reset_time_zoom)
                self.zoom_buttons[key] = extra
            box.addLayout(plot_header(self.plot_labels[key], self.axis_y.get(key), self.axis_x.get(key), extra))
            canvas = ChannelCanvas('#2563eb' if index % 2 == 0 else '#16a34a')
            canvas.x_label = 'Tempo [s]' if key in ('force', 'acceleration') else 'Frequência [Hz]'
            if key in ('force', 'acceleration'):
                canvas.overlays_above = True  # the windowed signal stays visible where both coincide
                canvas.setToolTip('Roda do mouse: zoom no tempo · arrastar: deslocar · duplo clique: registro inteiro')
            canvas.setMinimumSize(260, 140)
            box.addWidget(canvas)
            self.plots[key] = canvas
            if key == 'acceleration':
                # Force and acceleration share the time axis: zoom one, zoom both.
                for one, other in (('force', 'acceleration'), ('acceleration', 'force')):
                    self.plots[one].zoom_listeners.append(lambda zoom, other=other: self.zoom_linked(other, zoom))
            if key == 'fft_acceleration':
                link_zoom(self.plots['frf'], self.plots['phase'])  # magnitude and phase of the same FRF
            if key in ('force', 'acceleration'):
                canvas.view_listeners.append(self.update_zoom_buttons)
            plots.addWidget(panel, index//2, index % 2)
        self.quality = QLabel('Qualidade: aguardando batida.\nClique em uma captura para rever seus sinais.')
        self.quality.setWordWrap(True)
        plots.addWidget(self.quality, 3, 1)
        splitter.addWidget(right)
        splitter.setSizes([340, 1050])
        layout.addWidget(splitter)
        self.frf_view.currentIndexChanged.connect(self.change_frf_view)

    def frf_title(self, label):
        name = self.estimator.currentText()
        if name == 'H1 e H2':
            return f'FRF H1 (verde) e H2 (laranja) — {label} × Hz'
        if name == 'H1, H2 e Hv':
            return f'FRF H1 (verde), H2 (laranja) e Hv (azul-claro) — {label} × Hz'
        return f'FRF {name} — {label} × Hz'

    def change_frf_view(self, *_):
        for key, (_, label, _) in zip(('frf', 'phase'), frf_components(np.array([], complex), self.frf_view.currentIndex(),
                                                                   magnitude=self.axis_y['frf'].currentText())):
            self.plot_labels[key].setText(self.frf_title(label))
        self.results()
        if self.session and self.session.records and not (self.capture and self.capture.armed):
            record = self.pending if self.pending is not None else self.session.records[max(0, self.history.currentRow())]
            try:
                self.show_hit(record)  # FFT/PSD follow the frequency axis
            except OSError:
                pass

    def error(self, exc):
        self.status.setText(str(exc))
        QMessageBox.critical(self, 'Análise modal', str(exc))

    def work(self, action, done):
        self.busy = True
        self.refresh()
        start_worker(self.events, action, done)

    def connect_device(self):
        if self.backend:
            backend = self.backend
            def disconnected(_):
                self.backend = self.controller = None
                self.channels = []
                populate_channel_info(self)
                self.clear_setup()
                self.connection.setText('Desconectado')
                self.extra_sensors.set_channels([])
            self.work(backend.disconnect, disconnected)
            return
        backend = ModalSimulatorBackend() if self.mode.currentIndex() == 0 else LynxBackend()
        def connected(info):
            self.clear_setup()
            self.backend = backend
            self.channels = info.channels
            populate_channel_info(self)
            self.extra_sensors.set_channels(self.channels)
            self.connection.setText(info.name)
            for combo in (self.force_channel, self.response_channel):
                combo.clear()
                for ch in self.channels:
                    combo.addItem(f'CH {ch.number+1}: {ch.name} [{ch.unit}]', ch.number)
            self.response_channel.setCurrentIndex(min(1, len(self.channels)-1))
            previous = self.rate.currentText()
            self.rate.clear()
            self.rate.addItems([f'{r:g}' for r in info.available_sample_rates or ADS1800_SAMPLE_RATES])
            self.rate.setCurrentText(previous)
        self.work(lambda: backend.connect(self.ip.text()), connected)

    def read_config(self, require_channels=False, *, for_setup=False):
        values = {k: w.currentText() if isinstance(w, QComboBox) else w.value() for k, w in self.fields.items()}
        def rows(text, names=False):
            result = []
            for line in text.toPlainText().splitlines():
                if not line.strip():
                    continue
                items = [v.strip() for v in line.split(';')]
                if len(items) != (3 if names else 2):
                    raise ValueError('Use ponto e vírgula para separar as coordenadas.')
                result.append(([items[0]] if names else [])+[float(v.replace(',', '.')) for v in items[1 if names else 0:]])
            return result
        c = ModalConfig(**values, bandpass_enabled=self.bandpass.isChecked(), sample_rate=float(self.rate.currentText()), averages=self.averages.value(),
                        outline=rows(self.outline), points=rows(self.points, True), accelerometer=[self.ax.value(), self.ay.value()],
                        force_channel=self.force_channel.currentData() if self.force_channel.count() else 0,
                        response_channel=self.response_channel.currentData() if self.response_channel.count() else 1)
        c.additional_accelerometers = self.extra_sensors.sensors()
        text = self.temperature.text().strip()
        c.ambient_temperature_c = float(text.replace(',', '.')) if text else None
        if require_channels:
            by_id = {ch.number: ch for ch in self.channels}
            if any(s['channel'] not in by_id for s in c.sensors) or c.force_channel not in by_id:
                raise ValueError('Um dos canais configurados não está disponível no equipamento.')
            for key, factor in [('force', c.force_factor), ('response', c.response_factor)]:
                ch = by_id[getattr(c, key+'_channel')]
                if ch.engineering_min is not None and ch.engineering_max is not None:
                    setattr(c, key+'_limits', sorted([ch.engineering_min*factor, ch.engineering_max*factor]))
            for sensor in c.additional_accelerometers:
                ch = by_id[sensor['channel']]
                if ch.engineering_min is not None and ch.engineering_max is not None:
                    sensor['limits'] = sorted([ch.engineering_min*sensor['factor'], ch.engineering_max*sensor['factor']])
        if for_setup:
            rates = sorted(float(self.rate.itemText(i)) for i in range(self.rate.count()))
            safe_rate = next((r for r in rates if r >= 2000), max(rates))
            c = replace(c, sample_rate=safe_rate, duration=2, pretrigger=.05,
                        force_width=.03, bandpass_enabled=False, analysis_band=None,
                        response_window='Retangular', exponential_end=1,
                        rearm_noise_limits=(), trigger_offset=0)
        c.validate()
        if not for_setup and self.setup_study and self.setup_signature(c) == self.setup_form_signature:
            # Preserve the exact confirmed acquisition values despite display
            # rounding; geometry, averages and temperature come from the form.
            confirmed = ModalConfig.from_dict(json.loads(json.dumps(asdict(self.setup_study.recommendation.config))))
            c = replace(c, **{key: getattr(confirmed, key) for key in SETUP_KEYS})
            c.validate()
        elif not for_setup and self.loaded_values and self.setup_signature(c) == self.loaded_values[0]:
            # A loaded file keeps its exact values, including those without a
            # field (rest limits, trigger offset, band...), while the form is unchanged.
            c = replace(c, **self.loaded_values[1])
            c.validate()
        return c

    def preview_geometry(self):
        try:
            self.preview.config = self.read_config(for_setup=True)
            self.preview.update()
        except Exception as exc:
            self.error(exc)

    def save_config(self):
        try:
            c = self.read_config()
            study = self.setup_study if self.setup_study and self.setup_study.matches(c, SETUP_KEYS) else None
            path, _ = QFileDialog.getSaveFileName(self, 'Salvar configuração modal', 'modal.json', 'JSON (*.json)')
            if path:
                folder = save_configuration(path, c, study)
                self.setup_status.setText(
                    f'Configuração salva com o resultado do assistente (sinais em {folder.name}).' if folder else
                    'Configuração salva (sem resultado do assistente: configuração manual).')
        except Exception as exc:
            self.error(exc)

    def load_config(self):
        if self.busy or self.controller and self.controller.running:
            return
        if not self.backend:
            self.error(ValueError('Conecte ao equipamento ou simulador antes de carregar a configuração, para conferir os canais.'))
            return
        path, _ = QFileDialog.getOpenFileName(self, 'Carregar configuração modal', '', 'JSON (*.json)')
        if not path:
            return
        try:
            c, saved, warning = load_configuration(path)
            self.clear_setup()
            self.loaded_values = None
            if any(s['channel'] not in [ch.number for ch in self.channels] for s in c.sensors):
                raise ValueError('Canal de acelerômetro não disponível neste equipamento.')
            if self.rate.findText(f'{c.sample_rate:g}') < 0:
                raise ValueError('Taxa da configuração não disponível; conecte ao equipamento correspondente.')
            if any(combo.findData(channel) < 0 for combo, channel in [(self.force_channel, c.force_channel), (self.response_channel, c.response_channel)]):
                raise ValueError('Canais da configuração não estão disponíveis neste equipamento.')
            for key, widget in self.fields.items():
                if isinstance(widget, QComboBox):
                    widget.setCurrentText(getattr(c, key))
                else:
                    widget.setValue(getattr(c, key))
            self.rate.setCurrentText(f'{c.sample_rate:g}')
            self.bandpass.setChecked(c.bandpass_enabled)
            self.averages.setValue(c.averages)
            self.outline.setPlainText('\n'.join('; '.join(map(str, row)) for row in c.outline))
            self.points.setPlainText('\n'.join('; '.join(map(str, row)) for row in c.points))
            self.ax.setValue(c.accelerometer[0])
            self.ay.setValue(c.accelerometer[1])
            self.temperature.setText('' if c.ambient_temperature_c is None else f'{c.ambient_temperature_c:g}')
            self.extra_sensors.set_sensors(c.additional_accelerometers)
            for combo, channel in [(self.force_channel, c.force_channel), (self.response_channel, c.response_channel)]:
                if combo.findData(channel) >= 0:
                    combo.setCurrentIndex(combo.findData(channel))
            signature = self.setup_signature(self.read_config(True))
            self.loaded_values = (signature, {key: getattr(c, key) for key in SETUP_KEYS})
            if saved and saved.matches(c, SETUP_KEYS):
                self.setup_study, self.setup_form_signature = saved, signature
                when = (saved.saved_at or '')[:16].replace('T', ' ')
                self.setup_status.setText(f'Configuração confirmada pelo assistente{" em "+when if when else ""} '
                                          '(carregada de arquivo). Será registrada no próximo ensaio; '
                                          'alterar parâmetros de aquisição volta para configuração manual.')
            elif saved or warning:
                self.setup_status.setText((warning or 'Resultado do assistente não corresponde aos parâmetros do arquivo.')
                                          + ' Configuração manual com os valores do arquivo.')
            else:
                self.setup_status.setText('Configuração carregada (manual), com todos os valores do arquivo.')
            self.update_block_summary()
            self.preview_geometry()
        except Exception as exc:
            self.error(exc)

    def open_session(self):
        directory = QFileDialog.getExistingDirectory(self, 'Abrir pasta do ensaio (session.json)')
        if not directory:
            return
        try:
            session = ModalSession.load(directory)
            self.adopt_session(session)
        except Exception as exc:
            self.error(exc)
        self.refresh()

    def import_csv(self):
        from ads1800_app.ui.modal_import import import_csv
        import_csv(self)

    def release_session(self):
        """Finish the current test's pending writes before leaving it.

        Returns a warning text if some write failed (e.g. folder removed)."""
        if self.session is None:
            return ''
        errors = self.session.close()
        return ('Falha ao gravar arquivos do ensaio: ' + '; '.join(str(e) for _, e in errors)) if errors else ''

    def use_session(self, session):
        if session is not self.session:
            self.release_session()
        self.session = session
        session.start_background_writes()

    def adopt_session(self, session):
        self.capture = None
        self.pending = None
        self.use_session(session)
        self.set_sensors(session.config)
        self.post.set_session(session)
        self.point.clear()
        self.point.addItems([p[0] for p in session.config.points])
        self.geometry.config = session.config
        self.geometry.update()
        self.folder.setText(str(session.directory))
        self.update_history()
        self.results()
        if session.records:
            self.show_hit(session.records[-1])
        self.tabs.setCurrentIndex(1)
        self.status.setText('Ensaio aberto. Clique nas capturas para revisar; decisões atualizam as médias e os arquivos.'
                            + ''.join('\n'+w for w in session.load_warnings))
        self.refresh()

    def start(self):
        try:
            c = self.read_config(True)
            if self.setup_study and not self.setup_study.matches(c, SETUP_KEYS):
                raise ValueError('Parâmetros de aquisição alterados após o assistente (taxa, duração, trigger, janelas, '
                                 'filtro ou canais). Repita o assistente ou escolha Usar configuração manual.')
            directory = QFileDialog.getExistingDirectory(self, 'Pasta para o novo ensaio')
            if not directory:
                return
            channel_ids = [c.force_channel, *[s['channel'] for s in c.sensors]]
            selected = [replace(ch, enabled=True) for ch in self.channels if ch.number in channel_ids]
            config = ExperimentConfig(name='Ensaio modal', device_ip=self.ip.text(), sample_rate=c.sample_rate, channels=selected)
            path = Path(directory)/f'modal_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}'
            self.use_session(ModalSession(path, c, {'mode': self.mode.currentText(), 'device_ip': self.ip.text(),
                                                    'channels': [asdict(ch) for ch in selected]}))
            if self.setup_study:
                self.setup_study.save(path/'configuracao')
                self.session.metadata['modal_setup'] = self.setup_study.report()
                self.session.save_manifest()
            self.post.set_session(self.session)
            self.set_sensors(c)
            self.capture = ImpactCapture(c)
            self.indices = [ [ch.number for ch in selected].index(number) for number in channel_ids ]
            self.pending = None
            self.live = DisplayBuffer(len(channel_ids))
            self.live_filter = StreamingBandpass(c.sample_rate, c.low_cut, c.high_cut, len(channel_ids)) if c.bandpass_enabled else None
            self.history.setRowCount(0)
            for canvas in self.plots.values():
                canvas.times, canvas.values = np.array([]), np.array([])
                canvas.update()
            self.point.clear()
            self.point.addItems([p[0] for p in c.points])
            self.geometry.config = c
            self.geometry.update()
            self.folder.setText(str(path))
            self.controller = AcquisitionController(self.backend,
                lambda times, values: self.events.put_nowait(('data', times, values)),
                lambda exc: self.events.put(('acquisition_error', exc)))
            if isinstance(self.backend, ModalSimulatorBackend):
                self.backend.period = c.duration+1
            def started(_):
                self.session.metadata['acquisition_started_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
                self.session.save_manifest()
                self.lost = self.backend.samples_lost()
                self.tabs.setCurrentIndex(1)
                self.status.setText('Selecione o ponto e arme o trigger. Cada batida aguarda aceitação ou rejeição.')
                if self.automatic.isChecked():
                    self.point.setCurrentText(self.next_point() or c.points[0][0])
                    self.arm()
            self.work(lambda: self.controller.start(config), started)
        except Exception as exc:
            self.error(exc)

    def arm(self):
        if not self.capture or not self.controller or not self.controller.running or self.pending is not None:
            return
        if not self.session.directory.is_dir():
            self.status.setText('Pasta do ensaio indisponível. Use Sair do ensaio para iniciar outro.')
            return
        self.capture.arm(self.point.currentText())
        self.ready_announced = False
        self.pending = None
        self.status.setText('Preparando trigger: aguarde o aviso sonoro antes da batida.')
        self.refresh()

    def announce_ready(self):
        if self.capture and self.capture.ready and not self.ready_announced:
            self.ready_announced = True
            sounds.play('ready')
            prefix = getattr(self, 'auto_notice', '')
            self.auto_notice = ''
            point = self.capture.point
            count = f' ({self.accepted_count(point)}/{self.session.config.averages} aceitas)' if self.session else ''
            self.status.setText((prefix+' ' if prefix else '')+f'Pronto — pode realizar a batida no ponto {point}{count}.')

    def accepted_count(self, point):
        return sum(1 for r in self.session.records if r['point'] == point and r['status'] == 'aceita')

    def next_point(self, current=None):
        """First point, in order after ``current``, still below the target of accepted hits."""
        names = [p[0] for p in self.session.config.points]
        start = names.index(current)+1 if current in names else 0
        for name in names[start:]+names[:start]:
            if self.accepted_count(name) < self.session.config.averages:
                return name
        return None

    def automatic_toggled(self, checked):
        if checked and self.pending is not None and self.session and self.session.records and \
                self.pending is self.session.records[-1] and self.pending['status'] == 'pendente':
            self.auto_review()
        elif checked and self.capture and self.controller and self.controller.running and \
                not self.capture.armed and self.pending is None and not self.busy:
            self.arm()
        self.refresh()

    def auto_review(self):
        """Accept a hit without alerts, reject one with alerts, then rearm or advance."""
        record = self.pending
        point = record['point']
        accept = not record['issues']
        self.session.review(record, accept)
        self.post.invalidate()
        self.pending = None
        self.update_history()
        self.results()
        target = self.session.config.averages
        done = self.accepted_count(point)
        running = bool(self.capture and self.controller and self.controller.running)
        if not accept:
            sounds.play('failure')
            notice = f'Batida rejeitada no ponto {point} ({"; ".join(record["issues"])}); repita.'
        elif done < target:
            sounds.play('success')
            notice = f'Batida aceita no ponto {point} ({done}/{target}).'
        else:
            following = self.next_point(point)
            if following is None:
                sounds.play('finished')
                self.status.setText(f'Ensaio concluído: todos os pontos com {target} batidas aceitas. '
                                    'Resultados salvos; revise no Pós-processamento.')
                if running:
                    self.work(self.controller.stop, lambda _: None)
                return
            sounds.play('point')
            notice = f'Ponto {point} concluído ({done}/{target}). Próximo ponto: {following}.'
            self.point.setCurrentText(following)
        if running:
            self.arm()
        self.auto_notice = notice
        self.status.setText(notice+' Aguarde o aviso de pronto.')

    def apply_trigger_settings(self, threshold, polarity, gap):
        if not self.capture or self.capture.armed or self.pending is not None:
            raise ValueError('Cancele a espera e conclua a revisão antes de ajustar o trigger.')
        updated = replace(self.session.config, threshold=threshold, polarity=polarity, double_hit_gap=gap)
        updated.validate()
        previous = self.session.config
        self.session.config = updated
        try:
            self.session.save_manifest()
        except Exception:
            self.session.config = previous
            raise
        self.capture.config = updated
        self.fields['threshold'].setValue(threshold)
        self.fields['polarity'].setCurrentText(polarity)
        self.status.setText('Trigger atualizado para as próximas batidas. Arme quando estiver pronto.')

    def configure_trigger(self):
        if not self.capture or self.pending is not None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('Trigger durante o ensaio')
        form = QFormLayout(dialog)
        note = QLabel('Cancele a espera antes de ajustar. Alterações valem para as próximas batidas; duração, pré-trigger e janelas permanecem iguais.')
        note.setWordWrap(True)
        form.addRow(note)
        c = self.capture.config
        threshold = self.number(c.threshold, .0001, 1e9)
        polarity = QComboBox()
        polarity.addItems(['Absoluto', 'Positivo', 'Negativo'])
        polarity.setCurrentText(c.polarity)
        gap = self.number(c.double_hit_gap*1000, .001, c.duration*1000-.001)
        form.addRow('Limiar de força [N]', threshold)
        form.addRow('Polaridade', polarity)
        form.addRow('Intervalo sem contato para impacto duplo [ms]', gap)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                self.apply_trigger_settings(threshold.value(), polarity.currentText(), gap.value()/1000)
            except Exception as exc:
                self.error(exc)

    def leave_session(self):
        if self.busy:
            return
        if self.capture:
            self.capture.cancel()
        def cleared(_=None):
            warning = self.release_session()
            self.capture = self.session = self.pending = None
            self.controller = None
            self.live = DisplayBuffer(2)
            self.live_filter = None
            self.post.set_session(None)
            self.point.clear()
            self.history.setRowCount(0)
            self.geometry.config = ModalConfig()
            self.geometry.update()
            for canvas in self.plots.values():
                canvas.times = canvas.values = np.array([])
                canvas.update()
            self.folder.setText('Nenhum ensaio aberto.')
            self.progress.setText('0 batidas')
            self.quality.setText('Qualidade: aguardando ensaio.')
            self.status.setText('Ensaio encerrado na interface. Capturas já salvas permanecem no disco, se disponível.'
                                + (f'\n{warning}' if warning else ''))
            self.tabs.setCurrentIndex(0)
            self.refresh()
        if self.controller and self.controller.running:
            self.work(self.controller.stop, cleared)
        else:
            cleared()

    def cancel(self):
        self.capture.cancel()
        self.status.setText('Espera cancelada; registro incompleto descartado.')
        self.refresh()

    def stop(self):
        self.capture.cancel()
        self.work(self.controller.stop, lambda _: self.status.setText('Aquisição encerrada. Resultados salvos; capturas pendentes ainda podem ser revisadas.'))

    def zoom_linked(self, key, zoom):
        self.plots[key].set_zoom(zoom, notify=False)
        self.update_zoom_buttons()

    def reset_time_zoom(self):
        for key in ('force', 'acceleration'):
            self.plots[key].reset_zoom()
        self.update_zoom_buttons()

    def update_zoom_buttons(self):
        zoomed = self.plots['force'].zoomed() or self.plots['acceleration'].zoomed()
        for button in self.zoom_buttons.values():
            button.setEnabled(zoomed)

    def plot(self, key, x, y, fixed=None, overlay=None, live=False):
        """``overlay``: extra curves on the same x, as [(values, color)].
        ``live``: rolling display while armed; the time zoom applies to saved hits only."""
        canvas = self.plots[key]
        if key in ('force', 'acceleration'):
            # The live stream (time relative to now) and saved hits (time from the
            # trigger) keep separate zooms.
            canvas.zoom_context = 'live' if live else 'hit'
        x, y = np.asarray(x), np.asarray(y)
        overlay = [(np.asarray(v, float), color) for v, color in (overlay or [])]
        spectral = key in ('fft_force', 'fft_acceleration', 'frf', 'phase', 'coherence')
        if spectral and self.session and self.session.config.bandpass_enabled:
            maximum = self.session.config.high_cut
            visible = (x >= 0) & (x <= maximum)
            x, y = x[visible], y[visible]
            overlay = [(v[visible], color) for v, color in overlay]
            canvas.x_range = (0, maximum)
        elif len(x) > 1:
            canvas.x_range = (float(x[0]), float(x[-1]))
        canvas.log_x = bool(key in self.axis_x and self.axis_x[key].currentText() == 'Log')
        canvas.y_log_labels = bool(key in ('fft_force', 'fft_acceleration') and self.axis_y[key].currentText() == 'Log')
        if canvas.y_log_labels:
            # Values drawn as log10 (decades on the axis); zeros are not drawn.
            y = log10_positive(y)
            overlay = [(log10_positive(v), color) for v, color in overlay]
        if canvas.log_x and np.any(x > 0):
            # A log axis starts at the first nonzero bin (0 Hz has no position on it).
            canvas.x_range = (float(x[x > 0].min()), canvas.x_range[1])
        canvas.times, canvas.values = x, y
        canvas.overlays = overlay
        valid = np.asarray(y)[np.isfinite(y)]
        if overlay and len(valid):
            # The scale follows the main curve; overlays may widen it by at
            # most half its span (H2 blows up where the response is only noise).
            extra = np.concatenate([v[np.isfinite(v)] for v, _ in overlay])
            span = max(float(valid.max()-valid.min()), 1e-12)
            valid = np.concatenate([valid, np.clip(extra, valid.min()-span/2, valid.max()+span/2)])
        if fixed:
            canvas.y_range = fixed
        elif len(valid):
            low, high = float(valid.min()), float(valid.max())
            margin = max((high-low)*.08, abs(high)*.01, 1e-12)
            canvas.y_range = (low-margin, high+margin)
        if key in ('force', 'acceleration'):
            self.update_zoom_buttons()
        canvas.update()

    def show_hit(self, record):
        c = self.session.config
        sensor = max(0, self.sensor.currentIndex())
        d = self.session.read_capture(record['file'], ('force_N', 'F') + (
            ('acceleration_m_s2', 'A') if sensor == 0 else ('accelerations_m_s2', 'responses_A')))
        t = (np.arange(c.n)-c.pre)/c.sample_rate
        raw_a = d['acceleration_m_s2'] if sensor == 0 else d['accelerations_m_s2'][:, sensor]
        # Original = the signal the window receives (baseline removed, band-pass
        # if enabled); windowed = exactly what goes into the FFT (as in
        # hit_spectra, filtering once). Display only.
        force, acceleration = processed_signals(c, d['force_N'], raw_a)
        force_window, response_window = windows(c.for_sensor(sensor), d['force_N'])
        windowed_force, windowed_acceleration = force*force_window, acceleration*response_window
        self.plot('force', t, force, overlay=[(windowed_force, WINDOWED_COLOR)])
        self.plot('acceleration', t, acceleration, overlay=[(windowed_acceleration, WINDOWED_COLOR)])
        filtered = ', filtrado' if c.bandpass_enabled else ''
        for key, name, unit in (('force', 'Força', 'N'), ('acceleration', 'Aceleração', 'm/s²')):
            self.plot_labels[key].setText(f'{name} [{unit}] — <span style="color:#2563eb">original{filtered}</span> · '
                                          f'<span style="color:{WINDOWED_COLOR}">janelada</span>')
        freq = np.fft.rfftfreq(c.n, 1/c.sample_rate)
        for key, spectrum in [('fft_force', d['F']), ('fft_acceleration', d['A'] if sensor == 0 else d['responses_A'][sensor])]:
            amplitude = abs(spectrum)/c.n
            amplitude[1:-1 if c.n % 2 == 0 else None] *= 2
            if key == 'fft_acceleration':
                amplitude = acceleration_psd(c, spectrum)
            elif self.force_normalized.isChecked():
                amplitude = normalized_percent(freq, amplitude, c.high_cut if c.bandpass_enabled else None)
            self.plot(key, freq, amplitude)
        self.plot_labels['fft_force'].setText(
            'FFT da força [%]' if self.force_normalized.isChecked()
            else 'FFT da força [N]')
        contact = record.get('contact')
        contact_text = (f" | contato {contact['contact_ms']:.3g} ms ({contact['start_s']*1000:+.2f} a {contact['end_s']*1000:+.2f} ms)"
                        if contact else '')
        self.quality.setText(f"{record['point']} · {record['status']}\nPico: {record['peak_N']:.3g} N | S/R: {record['snr_dB']:.1f} dB{contact_text}\n"
                            f"{c.sensors[sensor]['name']} · RMS final / pós-trigger: {record.get('sensors', {}).get(c.sensors[sensor]['name'], record)['tail_ratio']:.1%}\n"+
                            ('\n'.join(record['issues']) or 'Sem alertas nos critérios automáticos.')+
                            '\nCritérios são indicativos; a aceitação é manual.')

    def results(self):
        if not self.session:
            return
        point = self.point.currentText()
        try:
            hits = self.session.hits(point, max(0, self.sensor.currentIndex()))
        except OSError:
            self.status.setText('Arquivos do ensaio indisponíveis. Use Sair do ensaio para continuar.')
            return
        choice = self.estimator.currentText()
        main = choice if choice in ('H2', 'Hv') else 'H1'
        names = {'H1 e H2': ['H2'], 'H1, H2 e Hv': ['H2', 'Hv']}.get(choice, [])
        f, estimates, coh, force_density = frf_estimates(self.session.config, hits, (main, *names))
        h = estimates[main]
        view = self.frf_view.currentIndex()
        scale = self.axis_y['frf'].currentText()
        self.axis_y['frf'].setEnabled(view in (0, 3))
        keep = reliable_phase_bins(self.session.config, hits, h, coh, force_density)
        components = frf_components(h, view, keep, magnitude=scale)
        extra = [[], []]
        for name in names:
            other = estimates[name]
            reference = components[1][0] if view == 3 else None
            for slot, (values, _, _) in zip(extra, frf_components(other, view, keep, reference, magnitude=scale)):
                slot.append((values, OVERLAY_COLORS[name]))
        for key, (values, label, fixed), overlay in zip(('frf', 'phase'), components, extra):
            self.plot_labels[key].setText(self.frf_title(label))
            self.plots[key].wrap_period = 360 if fixed == (-180, 180) else None
            self.plot(key, f, values, fixed, overlay)
        self.plot('coherence', f, coh, (0, 1))
        self.progress.setText(f'{point}: {len(hits)} / {self.session.config.averages} batidas aceitas\n'
                              + ('Coerência: precisa de ≥2 batidas.' if len(hits) < 2 else 'Médias espectrais das batidas aceitas.')
                              + (f'\nPassa-banda: {self.session.config.low_cut:g}–{self.session.config.high_cut:g} Hz' if self.session.config.bandpass_enabled else '\nPassa-banda desativado'))

    def point_changed(self):
        self.geometry.selected = self.point.currentText()
        self.geometry.update()
        self.results()

    def set_sensors(self, config):
        self.sensor.blockSignals(True)
        self.sensor.clear()
        self.sensor.addItems([s['name'] for s in config.sensors])
        self.sensor.blockSignals(False)

    def sensor_changed(self, *_):
        if not self.session:
            return
        self.results()
        if self.session.records and not (self.capture and self.capture.armed):
            record = self.pending if self.pending is not None else self.session.records[max(0, self.history.currentRow())]
            try:
                self.show_hit(record)
            except OSError:
                self.status.setText('Captura indisponível; use Sair do ensaio.')

    def update_history(self):
        fill_history(self)

    def review(self, accept):
        if self.pending is None:
            return
        try:
            self.session.review(self.pending, accept)
            self.post.invalidate()
            self.show_hit(self.pending)
            self.pending = None
            self.update_history()
            self.results()
            self.status.setText('Revisão salva. Arme o trigger para a próxima batida ou selecione outro ponto.')
            if accept and self.capture and self.controller and self.controller.running:
                self.arm()
        except Exception as exc:
            self.error(exc)
        self.refresh()

    def inspect(self, row, column=0):
        if self.busy or self.capture and self.capture.armed or self.pending is not None:
            return
        record = self.session.records[row]
        self.point.setCurrentText(record['point'])
        try:
            self.show_hit(record)
        except OSError:
            self.status.setText('Arquivo da captura indisponível. Use Sair do ensaio para continuar.')
            return
        self.pending = record  # Existing decisions may be revised, recomputing averages.
        self.status.setText('Revisando captura selecionada; aceite ou rejeite para continuar.')
        self.refresh()

    def export_hit(self):
        if not self.session or not self.session.records:
            return
        row = self.history.currentRow()
        record = self.pending if self.pending is not None else self.session.records[max(0, row)]
        path, _ = QFileDialog.getSaveFileName(self, 'Exportar batida', 'batida.csv', 'CSV (*.csv)')
        if path:
            try:
                multi = len(self.session.config.sensors) > 1
                d = self.session.read_capture(record['file'], ('time', 'force_N', 'acceleration_m_s2')
                                              + (('accelerations_m_s2',) if multi else ()))
                columns = [d['time'], d['force_N'], d['acceleration_m_s2']]
                header = 'tempo_s;forca_original_N;aceleracao_original_m_s2'
                if self.session.config.bandpass_enabled:
                    columns.extend(processed_signals(self.session.config, d['force_N'], d['acceleration_m_s2']))
                    header += ';forca_filtrada_N;aceleracao_filtrada_m_s2'
                for i, sensor in enumerate(self.session.config.sensors[1:], 1):
                    raw = d['accelerations_m_s2'][:, i]
                    columns.append(raw)
                    header += f';{sensor["name"]}_original_m_s2'
                    if self.session.config.bandpass_enabled:
                        columns.append(processed_signals(self.session.config, d['force_N'], raw)[1])
                        header += f';{sensor["name"]}_filtrada_m_s2'
                np.savetxt(path, np.column_stack(columns), delimiter=';', header=header, comments='')
            except Exception as exc:
                self.error(exc)

    def process(self):
        for event in drain(self.events, 60):
            try:
                if event[0] == 'done':
                    self.busy = False
                    event[1](event[2])
                elif event[0] in ('error', 'acquisition_error'):
                    if event[0] == 'error':
                        self.busy = False
                    if self.capture:
                        self.capture.cancel()
                    self.error(event[1])
                elif event[0] == 'data' and self.capture:
                    c = self.capture.config
                    times = event[1]
                    force = np.asarray(event[2][self.indices[0]])*c.force_factor
                    responses = [np.asarray(event[2][index])*sensor['factor'] for index, sensor in zip(self.indices[1:], c.sensors)]
                    acceleration = np.column_stack(responses)
                    lost = self.backend.samples_lost()
                    if lost > self.lost:
                        was_armed = self.capture.armed
                        self.capture.cancel()
                        if self.live_filter:
                            self.live_filter.reset()
                        self.status.setText('Perda de amostras: batida cancelada; rearme o trigger.')
                        if was_armed and self.automatic.isChecked() and self.pending is None:
                            sounds.play('failure')
                            self.lost = lost
                            self.arm()
                            self.auto_notice = 'Perda de amostras: batida descartada; repita.'
                    self.lost = lost
                    display_values = self.live_filter.apply([force, *responses]) if self.live_filter else [force, *responses]
                    self.live.append(times, display_values)
                    result = self.capture.feed(times, force, acceleration)
                    self.announce_ready()
                    if result:
                        self.pending, _ = self.session.capture(*result)
                        self.show_hit(self.pending)
                        self.update_history()
                        self.history.selectRow(len(self.session.records)-1)
                        self.status.setText('Batida salva. Revise os sinais e aceite ou rejeite a captura.')
                        if self.automatic.isChecked():
                            self.auto_review()
                    elif self.capture.pending is not None:
                        self.status.setText('Impacto detectado — capturando resposta…')
            except Exception as exc:
                if self.capture:
                    self.capture.cancel()
                if self.live_filter:
                    self.live_filter.reset()
                if isinstance(exc, OSError) and self.controller and self.controller.running and not self.busy:
                    self.work(self.controller.stop, lambda _: None)
                # Do not repeatedly open dialogs on a broken data stream.
                self.status.setText(f'Captura interrompida: {exc}')
        if self.session is not None:
            errors = self.session.take_write_errors()
            if errors:
                self.status.setText('Falha ao gravar arquivos do ensaio: ' + '; '.join(str(e) for _, e in errors))
        if self.capture and self.capture.armed:
            times, values = self.live.snapshot()
            if len(times):
                self.plot('force', times-times[-1], values[0], live=True)
                self.plot('acceleration', times-times[-1], values[1+max(0, self.sensor.currentIndex())], live=True)
                self.plot_labels['force'].setText('Força [N] × tempo [s] — ao vivo')
                self.plot_labels['acceleration'].setText('Aceleração [m/s²] × tempo [s] — ao vivo')
        self.refresh()

    def refresh(self):
        running = bool(self.controller and self.controller.running)
        armed = bool(self.capture and self.capture.armed)
        self.settings.setEnabled(not running and not self.busy)
        self.channel_settings.setEnabled(not running and not self.busy)
        self.geometry_settings.setEnabled(not running and not self.busy)
        self.mode.setEnabled(not self.backend and not self.busy)
        self.ip.setEnabled(not self.backend and not self.busy)
        self.connect_button.setEnabled(not running and not self.busy)
        self.connect_button.setText('Desconectar' if self.backend else 'Conectar')
        self.start_button.setEnabled(bool(self.backend) and not running and not self.busy and self.pending is None)
        self.setup_button.setEnabled(bool(self.backend) and not running and not self.busy and self.pending is None)
        self.manual_button.setEnabled(not running and not self.busy)
        self.open_button.setEnabled(not running and not self.busy and self.pending is None)
        self.import_button.setEnabled(not running and not self.busy and self.pending is None)
        self.arm_button.setEnabled(running and not armed and self.pending is None and not self.busy)
        self.cancel_button.setEnabled(armed and not self.busy)
        self.stop_button.setEnabled(running and not self.busy)
        self.trigger_button.setEnabled(running and not armed and self.pending is None and not self.busy)
        self.leave_button.setEnabled(self.session is not None and not self.busy)
        self.point.setEnabled(not armed and self.pending is None and not self.busy)
        self.sensor.setEnabled(self.session is not None and not self.busy)
        self.accept_button.setEnabled(self.pending is not None and not self.busy)
        self.reject_button.setEnabled(self.pending is not None and not self.busy)
        refresh_actions(self)
        self.post.refresh(running, self.busy)

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
            return
        if self.backend:
            event.ignore()
            if self.capture:
                self.capture.cancel()
            self.work(*device_shutdown(self))
            return
        self.release_session()
        self.timer.stop()
        event.accept()


def run():
    app = QApplication.instance() or QApplication(sys.argv)
    window = ModalApp()
    window.show()
    sys.exit(app.exec())
