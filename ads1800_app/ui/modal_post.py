"""Post-processing controls, FRF fit comparison and measured mode animation."""
from datetime import datetime
import uuid

import numpy as np
from PyQt6.QtCore import QPointF, Qt, QTimer, QRectF
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QDoubleSpinBox, QSpinBox, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QComboBox, QSplitter, QSlider, QTabWidget, QFileDialog, QGroupBox, QCheckBox, QMessageBox,
    QListWidget, QListWidgetItem)

from ads1800_app.modal_post import (PostSettings, StabilitySettings, prepare_data, fit_modes, export_results,
                                    average_frf_magnitude, mac_pairs)
from ads1800_app.modal import FORCE_WINDOWS, RESPONSE_WINDOWS
from ads1800_app.modal_ema import identify_ema, reconstruct_ema
from ads1800_app.ui.stabilization import StabilizationCanvas
from ads1800_app.ui.modal_coherence_view import CoherencePage
from ads1800_app.ui.plots import ChannelCanvas, envelope_indices, link_zoom
from ads1800_app.ui.frf_view import FRF_VIEWS, MAGNITUDE_SCALES, frf_components, shows_magnitude, magnitude_values
from ads1800_app.ui.axis_controls import axis_combo, frequency_combo, plot_header
from ads1800_app.ui.mode_view import ModeView, VIEWS
from ads1800_app.ui.mac_view import MacPage
from ads1800_app.frf_phase import PHASE_COHERENCE_MIN, reliable_bins

AVERAGE_ITEM = 'Média de todos os pontos'


class Comparison(ChannelCanvas):
    def __init__(self):
        super().__init__('#2563eb')
        self.x_label = 'Frequência [Hz]'
        self.model = np.array([])

    def paintEvent(self, event):
        super().paintEvent(event)
        if len(self.model) != len(self.times) or not len(self.times):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.plot_rect()
        p.setClipRect(rect)
        # Same x/y mapping as the measured curve (log frequency included).
        self.paint_curve(p, rect, np.asarray(self.model, float), '#e87916', Qt.PenStyle.DashLine, 1.5)
        self.paint_frequency_markers(p)


class PostPanel(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.session = None
        self.result = None
        self.computing = False
        layout = QVBoxLayout(self)
        self.controls = QWidget()
        grid = QGridLayout(self.controls)
        self.fields = {}
        for index, (key, label, default, low, high, digits) in enumerate([
            ('fmin', 'Frequência mínima [Hz]', 5, .001, 1e6, 3),
            ('fmax', 'Frequência máxima [Hz]', 200, .002, 1e6, 3),
            ('min_coherence', 'Coerência mínima', .8, 0, 1, 2),
            ('exponential_end', 'Resíduo da exponencial comum (1 = sem janela)', .01, .00001, 1, 5),
            ('prominence_db', 'Proeminência dos picos [dB]', 3, .1, 100, 1)]):
            w = QDoubleSpinBox()
            w.setDecimals(digits)
            w.setRange(low, high)
            w.setValue(default)
            self.fields[key] = w
            grid.addWidget(QLabel(label), index//3*2, index % 3)
            grid.addWidget(w, index//3*2+1, index % 3)
            w.valueChanged.connect(self.invalidate)
        for col, (key, label, default, high) in enumerate([
            ('max_modes', 'Máximo de candidatos automáticos', 6, 12),
            ('min_hits', 'Mínimo de batidas aceitas por ponto', 2, 10000)]):
            w = QSpinBox()
            w.setRange(1, high)
            w.setValue(default)
            self.fields[key] = w
            grid.addWidget(QLabel(label), 4, col)
            grid.addWidget(w, 5, col)
            w.valueChanged.connect(self.invalidate)
        self.seeds = QLineEdit()
        self.seeds.setPlaceholderText('Automático, ou frequências em Hz: 35; 90')
        self.seeds.textChanged.connect(self.invalidate)
        grid.addWidget(QLabel('Candidatos manuais (opcional)'), 4, 2)
        grid.addWidget(self.seeds, 5, 2)
        self.engine = QComboBox()
        self.engine.addItems(['sdypy-EMA · LSCF + LSFD', 'Ajuste de modos reais (anterior)'])
        self.engine.currentIndexChanged.connect(self.invalidate)
        grid.addWidget(QLabel('Identificação modal'), 6, 0)
        grid.addWidget(self.engine, 7, 0)
        self.polynomial_order = QSpinBox()
        self.polynomial_order.setRange(3, 60)
        self.polynomial_order.setValue(20)
        self.polynomial_order.valueChanged.connect(self.invalidate)
        grid.addWidget(QLabel('Limite polinomial LSCF (ordem dinâmica = 2×)'), 6, 1)
        grid.addWidget(self.polynomial_order, 7, 1)
        self.stability_fields = {}
        tolerances = QHBoxLayout()
        for name, title, default, low, high in [('frequency_tolerance', 'Δf %', 1, .01, 50),
                                               ('damping_tolerance', 'Δζ %', 5, .01, 100),
                                               ('min_mac', 'MAC', .95, 0, 1)]:
            box = QDoubleSpinBox()
            box.setDecimals(2)
            box.setRange(low, high)
            box.setValue(default)
            box.valueChanged.connect(self.invalidate)
            self.stability_fields[name] = box
            tolerances.addWidget(QLabel(title))
            tolerances.addWidget(box)
        grid.addWidget(QLabel('Tolerâncias entre ordens adjacentes'), 6, 2)
        grid.addLayout(tolerances, 7, 2)
        grid.addWidget(self.make_treatment(), 8, 0, 1, 3)
        grid.addWidget(self.make_point_selection(), 9, 0, 1, 3)
        layout.addWidget(self.controls)
        reference_row = QHBoxLayout()
        self.identification = QComboBox()
        self.identification.addItems(['MISO — acelerômetro selecionado', 'MIMO — todos os acelerômetros'])
        self.identification.currentIndexChanged.connect(self.reference_changed)
        reference_row.addWidget(self.identification)
        reference_row.addWidget(QLabel('Acelerômetro de referência para a identificação:'))
        self.reference = QComboBox()
        self.reference.addItem('A1')
        self.reference.currentIndexChanged.connect(self.reference_changed)
        reference_row.addWidget(self.reference)
        layout.addLayout(reference_row)
        row = QHBoxLayout()
        self.calculate = QPushButton('Calcular frequências, amortecimentos e modos')
        self.calculate.clicked.connect(self.compute)
        row.addWidget(self.calculate)
        self.export = QPushButton('Salvar pós-processamento')
        self.export.clicked.connect(self.save)
        row.addWidget(self.export)
        self.report_button = QPushButton('Gerar relatório…')
        self.report_button.clicked.connect(self.make_report)
        row.addWidget(self.report_button)
        layout.addLayout(row)
        self.summary = QLabel('Abra um ensaio ou finalize uma aquisição para calcular os modos.')
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        splitter = QSplitter()
        left = QWidget()
        left_box = QVBoxLayout(left)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['Modo', 'Natural [Hz]', 'ζ [%]', 'Verificação'])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.currentCellChanged.connect(lambda row, col, *_: self.select_mode(row, col))
        left_box.addWidget(self.table)
        self.components = QTableWidget(0, 3)
        self.components.setHorizontalHeaderLabels(['Ponto', 'Z real', 'Z imaginário'])
        self.components.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        left_box.addWidget(self.components)
        self.notes = QLabel('Formas normalizadas: maior componente = +1.\n'
            'A hipótese é de estrutura linear e recíproca com modos reais.\n'
            'Modos com nó na referência fixa podem não ser observados.')
        self.notes.setWordWrap(True)
        left_box.addWidget(self.notes)
        splitter.addWidget(left)
        right = QWidget()
        right_box = QVBoxLayout(right)
        self.view = ModeView()
        right_box.addWidget(self.view)
        animation = QHBoxLayout()
        self.pause = QPushButton('Pausar animação')
        self.pause.clicked.connect(self.toggle_animation)
        animation.addWidget(self.pause)
        animation.addWidget(QLabel('Ampliação'))
        amplitude = QSlider(Qt.Orientation.Horizontal)
        amplitude.setRange(0, 70)
        amplitude.setValue(25)
        amplitude.valueChanged.connect(self.set_amplitude)
        animation.addWidget(amplitude)
        right_box.addLayout(animation)
        display = QHBoxLayout()
        display.addWidget(QLabel('Vista:'))
        self.view_choice = QComboBox()
        self.view_choice.addItems(list(VIEWS))
        self.view_choice.setToolTip('Vistas prontas; arraste no desenho para girar livremente.')
        self.view_choice.activated.connect(lambda _: self.view.set_view(self.view_choice.currentText()))
        display.addWidget(self.view_choice)
        self.view_options = {}
        for key, text, checked in (('show_mesh', 'Malha', True), ('show_point_labels', 'Nomes dos pontos', False),
                                   ('show_sensors', 'Acelerômetros', True), ('show_sensor_labels', 'Nomes dos acelerômetros', False)):
            box = QCheckBox(text)
            box.setChecked(checked)
            box.toggled.connect(lambda value, key=key: (setattr(self.view, key, value), self.view.update()))
            display.addWidget(box)
            self.view_options[key] = box
        display.addStretch()
        right_box.addLayout(display)
        comparison_row = QHBoxLayout()
        self.comparison_legend = QLabel('FRF azul: medida · laranja: ajustada')
        comparison_row.addWidget(self.comparison_legend)
        self.point = QComboBox()
        self.point.currentIndexChanged.connect(self.show_comparison)
        comparison_row.addWidget(self.point)
        right_box.addLayout(comparison_row)
        self.frf_view = QComboBox()
        self.frf_view.addItems(FRF_VIEWS)
        self.frf_view.currentIndexChanged.connect(self.show_comparison)
        right_box.addWidget(self.frf_view)
        self.magnitude_scale = axis_combo(MAGNITUDE_SCALES, 'Módulo da FRF: linear ou dB (20·log10, ref. 1 (m/s²)/N).')
        self.magnitude_scale.currentIndexChanged.connect(self.show_comparison)
        self.comparison_x = [frequency_combo(self.show_comparison), frequency_combo(self.show_comparison)]
        self.comparison = Comparison()
        self.comparison_secondary = Comparison()
        link_zoom(self.comparison, self.comparison_secondary)  # same frequency axis
        self.comparison_labels = [QLabel('Magnitude [(m/s²)/N]'), QLabel('Fase [graus]')]
        comparison_charts = QHBoxLayout()
        for label, canvas, y, x in zip(self.comparison_labels, (self.comparison, self.comparison_secondary),
                                       (self.magnitude_scale, None), self.comparison_x):
            column = QVBoxLayout()
            column.addLayout(plot_header(label, y, x))
            column.addWidget(canvas)
            comparison_charts.addLayout(column)
        right_box.addLayout(comparison_charts)
        self.error_label = QLabel('Módulo da acelerância [(m/s²)/N] × frequência [Hz]')
        right_box.addWidget(self.error_label)
        self.result_tabs = QTabWidget()
        self.result_tabs.addTab(right, 'Formas e FRF')
        stability_page = QWidget()
        stability_box = QVBoxLayout(stability_page)
        self.stability_canvas = StabilizationCanvas()
        stability_box.addWidget(self.stability_canvas, 1)
        legend = QLabel('Cinza: novo · azul: frequência · laranja: frequência + amortecimento · verde: + MAC\n'
                        'Borda vermelha: selecionado. Clique para marcar uma ocorrência de cada modo e aplique.\n'
                        'Linhas roxas tracejadas: frequências do ajuste selecionado. Estabilidade não certifica um modo físico.')
        legend.setWordWrap(True)
        stability_box.addWidget(legend)
        self.selection_label = QLabel('Sem polos selecionados.')
        stability_box.addWidget(self.selection_label)
        self.apply_poles = QPushButton('Aplicar polos selecionados (LSFD)')
        self.apply_poles.clicked.connect(self.reconstruct)
        self.stability_canvas.selection_changed.connect(self.selection_updated)
        stability_box.addWidget(self.apply_poles)
        self.mac_label = QLabel('Matriz MAC na aba MAC, após selecionar modos.')
        self.mac_label.setWordWrap(True)
        stability_box.addWidget(self.mac_label)
        self.result_tabs.addTab(stability_page, 'Diagrama de estabilização')
        self.mac_page = MacPage()
        self.result_tabs.addTab(self.mac_page, 'MAC')
        self.coherence = CoherencePage(self)
        self.result_tabs.addTab(self.coherence, 'Coerências')
        splitter.addWidget(self.result_tabs)
        splitter.setSizes([460, 800])
        layout.addWidget(splitter, 1)

    def make_point_selection(self):
        """Impact points used by the fit, MAC, mean FRF and report.

        Unchecked points keep their geometry and captures; the choice is saved
        with the test (``post_excluded_points``) and restored on opening."""
        box = QGroupBox('Pontos usados no pós-processamento')
        row = QHBoxLayout(box)
        self.point_list = QListWidget()
        self.point_list.setFlow(QListWidget.Flow.LeftToRight)
        self.point_list.setWrapping(True)
        self.point_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.point_list.setMaximumHeight(78)
        self.point_list.itemChanged.connect(self.points_changed)
        row.addWidget(self.point_list, 1)
        buttons = QVBoxLayout()
        for text, state in (('Todos', True), ('Nenhum', False)):
            button = QPushButton(text)
            button.clicked.connect(lambda _=False, state=state: self.check_all_points(state))
            buttons.addWidget(button)
        row.addLayout(buttons)
        self.points_label = QLabel()
        row.addWidget(self.points_label)
        return box

    def fill_points(self):
        """(Re)build the list; counts follow the accepted hits."""
        self.point_list.blockSignals(True)
        self.point_list.clear()
        if self.session:
            excluded = set(getattr(self.session, 'metadata', {}).get('post_excluded_points', []))
            for name, *_ in self.session.config.points:
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, name)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked if name in excluded else Qt.CheckState.Checked)
                self.point_list.addItem(item)
        self.point_list.blockSignals(False)
        self.update_point_counts()

    def update_point_counts(self):
        if not self.session:
            self.points_label.setText('')
            return
        counts = {}
        for record in getattr(self.session, 'records', []):
            if record['status'] == 'aceita':
                counts[record['point']] = counts.get(record['point'], 0)+1
        self.point_list.blockSignals(True)
        for i in range(self.point_list.count()):
            item = self.point_list.item(i)
            name = item.data(Qt.ItemDataRole.UserRole)
            item.setText(f'{name} ({counts.get(name, 0)})')
        self.point_list.blockSignals(False)
        used = len(self.selected_points())
        self.points_label.setText(f'{used} de {self.point_list.count()} pontos\n(entre parênteses:\nbatidas aceitas)')

    def selected_points(self):
        return [self.point_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.point_list.count())
                if self.point_list.item(i).checkState() == Qt.CheckState.Checked]

    def excluded_points(self):
        return tuple(self.point_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.point_list.count())
                     if self.point_list.item(i).checkState() != Qt.CheckState.Checked)

    def check_all_points(self, state):
        self.point_list.blockSignals(True)
        for i in range(self.point_list.count()):
            self.point_list.item(i).setCheckState(Qt.CheckState.Checked if state else Qt.CheckState.Unchecked)
        self.point_list.blockSignals(False)
        self.points_changed()

    def points_changed(self, *_):
        if self.session:
            excluded = list(self.excluded_points())
            if excluded != self.session.metadata.get('post_excluded_points', []):
                self.session.metadata['post_excluded_points'] = excluded
                try:
                    self.session.save_manifest()
                except OSError as exc:
                    self.owner.error(exc)
        self.view.excluded = set(self.excluded_points())
        self.view.update()
        self.update_point_counts()
        self.invalidate()

    def make_treatment(self):
        """Treatment recomputed from the raw signals; the test itself is unchanged."""
        box = QGroupBox('Tratamento dos sinais no pós-processamento — recalculado dos sinais brutos, '
                        'sem alterar o ensaio')
        grid = QGridLayout(box)
        self.treatment = {}
        self.treatment['bandpass_enabled'] = QCheckBox('Passa-banda')
        for col, (key, label, low, high, digits) in enumerate([
                ('low_cut', 'Corte inferior [Hz]', .0001, 1e6, 3), ('high_cut', 'Corte superior [Hz]', .0001, 1e6, 3)], 1):
            w = QDoubleSpinBox()
            w.setDecimals(digits)
            w.setRange(low, high)
            self.treatment[key] = w
            grid.addWidget(QLabel(label), 0, col)
            grid.addWidget(w, 1, col)
        grid.addWidget(self.treatment['bandpass_enabled'], 1, 0)
        self.treatment['force_window'] = QComboBox()
        self.treatment['force_window'].addItems(FORCE_WINDOWS)
        self.treatment['response_window'] = QComboBox()
        self.treatment['response_window'].addItems(RESPONSE_WINDOWS)
        width = QDoubleSpinBox()
        width.setDecimals(5)
        width.setRange(.00001, 600)
        taper = QDoubleSpinBox()
        taper.setDecimals(3)
        taper.setRange(0, 1)
        taper.setSingleStep(.05)
        taper.setToolTip('Fração do contato em transição cosseno: 0 = retangular entre os cruzamentos por zero, 1 = Hann.')
        self.treatment['force_width'] = width
        self.treatment['force_taper'] = taper
        for col, (key, label) in enumerate([('force_window', 'Janela da força'),
                                            ('force_width', 'Duração / busca da janela de força [s]'),
                                            ('force_taper', 'Alfa da Tukey adaptativa'),
                                            ('response_window', 'Janela da resposta')]):
            grid.addWidget(QLabel(label), 2, col)
            grid.addWidget(self.treatment[key], 3, col)
        for w in self.treatment.values():
            signal = w.toggled if isinstance(w, QCheckBox) else w.currentIndexChanged if isinstance(w, QComboBox) else w.valueChanged
            signal.connect(self.treatment_changed)
        self.estimator = QComboBox()
        self.estimator.addItems(['H1', 'H2', 'Hv'])
        self.estimator.setToolTip('Estimador da FRF usado no ajuste e na comparação. H1 = Sfa/Sff (padrão); '
                                  'H2 = Saa/Saf; Hv = √(H1·H2), ruído nos dois canais. A coerência não depende da escolha.')
        self.estimator.currentIndexChanged.connect(self.treatment_changed)
        grid.addWidget(QLabel('Estimador da FRF (ajuste e comparação)'), 4, 0)
        grid.addWidget(self.estimator, 4, 1)
        self.restore_treatment = QPushButton('Restaurar valores do ensaio')
        self.restore_treatment.clicked.connect(lambda: self.load_treatment(self.session.config) if self.session else None)
        grid.addWidget(self.restore_treatment, 1, 3)
        self.apply_treatment = QPushButton('Aplicar este tratamento ao ensaio…')
        self.apply_treatment.setToolTip('Grava o tratamento no ensaio e reprocessa as batidas salvas '
                                        '(o mesmo que Tratamento dos sinais… no Monitor).')
        self.apply_treatment.clicked.connect(self.apply_to_session)
        grid.addWidget(self.apply_treatment, 0, 3)
        return box

    def load_treatment(self, config):
        for w in self.treatment.values():
            w.blockSignals(True)
        self.treatment['bandpass_enabled'].setChecked(config.bandpass_enabled)
        for key in ('low_cut', 'high_cut', 'force_width', 'force_taper'):
            self.treatment[key].setValue(getattr(config, key))
        self.treatment['force_window'].setCurrentText(config.force_window)
        # As before, a Hann response from the test is not carried into the fit
        # (it biases damping); it stays available as an explicit choice.
        self.treatment['response_window'].setCurrentText('Retangular' if config.response_window == 'Hann' else config.response_window)
        for w in self.treatment.values():
            w.blockSignals(False)
        self.fields['exponential_end'].blockSignals(True)
        self.fields['exponential_end'].setValue(config.exponential_end if config.response_window == 'Exponencial' else 1)
        self.fields['exponential_end'].blockSignals(False)
        self.treatment_changed()

    def treatment_values(self):
        t = self.treatment
        return dict(bandpass_enabled=t['bandpass_enabled'].isChecked(), low_cut=t['low_cut'].value(),
                    high_cut=t['high_cut'].value(), force_window=t['force_window'].currentText(),
                    force_width=t['force_width'].value(), force_taper=t['force_taper'].value(),
                    response_window=t['response_window'].currentText())

    def settings(self):
        return PostSettings(**{k: w.value() for k, w in self.fields.items()}, **self.treatment_values(),
                            estimator=self.estimator.currentText(), excluded_points=self.excluded_points())

    def treatment_changed(self, *_):
        t = self.treatment
        for key in ('low_cut', 'high_cut'):
            t[key].setEnabled(t['bandpass_enabled'].isChecked())
        t['force_taper'].setEnabled(t['force_window'].currentText() == 'Tukey adaptativa')
        t['force_width'].setEnabled(t['force_window'].currentText() in ('Força', 'Tukey adaptativa'))
        self.fields['exponential_end'].setEnabled(t['response_window'].currentText() == 'Exponencial')
        self.invalidate()

    def apply_to_session(self):
        owner = self.owner
        if self.session is None or owner.busy:
            return
        if owner.capture and owner.capture.armed:
            owner.error(ValueError('Cancele a espera do trigger antes de alterar o tratamento do ensaio.'))
            return
        values = dict(self.treatment_values(), averages=self.session.config.averages,
                      exponential_end=self.fields['exponential_end'].value())
        if values['response_window'] == 'Exponencial' and values['exponential_end'] == 1:
            values['response_window'] = 'Retangular'
        answer = QMessageBox.question(self, 'Aplicar tratamento ao ensaio',
                                      'Gravar este tratamento no ensaio e reprocessar todas as batidas salvas? '
                                      'Médias, coerências e FRFs da aquisição passam a usá-lo.')
        if answer == QMessageBox.StandardButton.Yes:
            from ads1800_app.ui.modal_review import apply_processing
            apply_processing(owner, values)

    def set_session(self, session):
        self.session = session
        self.reference.blockSignals(True)
        self.reference.clear()
        if session:
            self.reference.addItems([s['name'] for s in session.config.sensors])
        self.reference.blockSignals(False)
        self.view.config = session.config if session else None
        if session:
            nyquist = session.config.sample_rate/2
            low = session.config.low_cut if session.config.bandpass_enabled else .001
            high = session.config.high_cut if session.config.bandpass_enabled else nyquist
            self.fields['fmax'].setValue(min(max(200, low+(high-low)/2), high))
            self.fields['fmin'].setValue(max(low, min(5, high/10)))
            if session.config.analysis_band:
                self.fields['fmin'].setValue(session.config.analysis_band[0])
                self.fields['fmax'].setValue(session.config.analysis_band[1])
            self.load_treatment(session.config)
        self.fill_points()
        self.view.excluded = set(self.excluded_points())
        self.invalidate()

    def reference_changed(self, *_):
        mimo = self.identification.currentIndex() == 1
        self.reference.setEnabled(not mimo)
        self.engine.setEnabled(not mimo)
        if mimo:
            self.engine.setCurrentIndex(0)
        if self.session and self.reference.currentIndex() >= 0:
            self.view.config = self.session.config if mimo else self.session.config.for_sensor(self.reference.currentIndex())
        self.invalidate()

    def invalidate(self, *_):
        self.result = None
        self.table.setRowCount(0)
        self.components.setRowCount(0)
        self.view.shape = {}
        self.view.shape_imag = {}
        self.view.mode_label = 'Nenhum modo selecionado'
        self.view.update()
        for canvas in (self.comparison, self.comparison_secondary):
            canvas.times = canvas.values = canvas.model = np.array([])
            canvas.update()
        self.stability_canvas.set_result(None)
        self.mac_label.setText('Matriz MAC na aba MAC, após selecionar modos.')
        self.mac_page.set_modes([])
        self.update_markers([])
        self.summary.setText('Resultados não calculados ou desatualizados. Calcule com as batidas atualmente aceitas.')
        self.notes.setText('Formas relativas para estrutura linear e recíproca.\n'
                           'Modos com nó na referência fixa podem não ser observados.')
        self.error_label.setText('Módulo da acelerância [(m/s²)/N] × frequência [Hz]')
        self.export.setEnabled(False)
        self.report_button.setEnabled(False)
        if hasattr(self, 'coherence'):
            self.coherence.on_invalidate()
        if hasattr(self, 'point_list'):
            self.update_point_counts()

    def update_markers(self, frequencies):
        for canvas in [self.comparison, self.comparison_secondary, *[self.owner.plots[key] for key in ('fft_force', 'fft_acceleration', 'frf', 'phase', 'coherence')]]:
            canvas.frequency_markers = list(frequencies)
            canvas.update()

    def selection_updated(self):
        self.selection_label.setText(f'{len(self.stability_canvas.selected)} polos marcados; aplique para atualizar FRF, formas e linhas.')

    def reconstruct(self):
        if not self.result or '_ema_context' not in self.result or self.owner.busy:
            return
        context = self.result['_ema_context']
        selected = [list(key) for key in sorted(self.stability_canvas.selected)]
        self.owner.work(lambda: reconstruct_ema(context, selected), self.display)

    def refresh(self, running, busy):
        if getattr(self, 'reporting', False) and not busy:
            self.reporting = False
            if self.summary.text() == 'Gerando relatório e figuras…':
                self.summary.setText('Relatório não gerado. Os resultados continuam disponíveis; confira a mensagem de erro e tente novamente.')
        if self.computing and not busy:
            self.computing = False
            if self.result is None:
                self.summary.setText('Cálculo não concluído. Confira a mensagem de erro e revise os parâmetros.')
        allowed = self.session is not None and not running and not busy and self.owner.pending is None
        self.controls.setEnabled(not busy)
        self.reference.setEnabled(not busy and self.identification.currentIndex() == 0)
        self.identification.setEnabled(not busy)
        self.engine.setEnabled(not busy and self.identification.currentIndex() == 0)
        self.calculate.setEnabled(allowed)
        self.export.setEnabled(allowed and self.result is not None)
        self.report_button.setEnabled(allowed and self.result is not None and bool(self.result['modes']))
        self.apply_poles.setEnabled(allowed and self.result is not None and '_ema_context' in self.result)
        self.apply_treatment.setEnabled(self.session is not None and not busy and
                                        not (self.owner.capture and self.owner.capture.armed))
        self.restore_treatment.setEnabled(self.session is not None and not busy)
        self.stability_canvas.setEnabled(not busy)
        self.coherence.refresh(busy)

    def compute(self):
        if self.session is None or self.owner.busy or self.owner.controller and self.owner.controller.running:
            return
        try:
            settings = self.settings()
            settings.validate(self.session.config.sample_rate/2)
            from ads1800_app.modal_post import treatment_config
            treatment_config(self.session.config, settings)  # validates filter and windows
            seeds = [float(x.strip().replace(',', '.')) for x in self.seeds.text().split(';')] if self.seeds.text().strip() else None
        except Exception as exc:
            self.owner.error(exc)
            return
        self.invalidate()
        self.summary.setText('Recalculando FRFs aceitas e ajustando os modos…')
        self.computing = True
        session = self.session
        sensor = None if self.identification.currentIndex() == 1 else max(0, self.reference.currentIndex())
        engine = self.engine.currentIndex()
        order = self.polynomial_order.value()
        stability = StabilitySettings(frequency_tolerance=self.stability_fields['frequency_tolerance'].value()/100,
                                      damping_tolerance=self.stability_fields['damping_tolerance'].value()/100,
                                      min_mac=self.stability_fields['min_mac'].value())
        def run():
            data = prepare_data(session, settings, sensor)
            result = (identify_ema(data, settings, seeds, order, stability) if engine == 0
                      else fit_modes(data, settings, seeds))
            result['excluded_points'] = list(settings.excluded_points)
            return result
        self.owner.work(run, self.display)

    def display(self, result):
        self.computing = False
        self.result = result
        self.update_markers([m['frequency_hz'] for m in result['modes']])
        self.stability_canvas.set_result(result)
        self.selection_updated()
        self.table.setRowCount(len(result['modes']))
        for row, mode in enumerate(result['modes']):
            for col, value in enumerate([str(row+1), f"{mode['frequency_hz']:.4f}", f"{mode['damping_ratio']*100:.4f}",
                                         '; '.join(mode['warnings']) or 'Conferir ajuste da FRF']):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self.point.clear()
        self.point.addItems(result['point_ids'])
        if len(result['point_ids']) > 1:
            self.point.addItem(AVERAGE_ITEM)
        error = max([v for v in result['relative_fit_error'].values() if v is not None], default=0)
        self.summary.setText(f"{result.get('identification', 'MISO')} · {len(result['modes'])} modos estimados · erro máximo da FRF: {error:.1%} · "
                               f"resolução: {result['frequency_resolution_hz']:.4g} Hz · exponencial considerada no ajuste.")
        if not result['modes']:
            self.summary.setText('Nenhum polo selecionado automaticamente. Revise o diagrama e selecione os modos para reconstruir a FRF.')
        warnings = result['warnings']
        self.notes.setText('Formas relativas, sem normalização por massa. Pontos sem estimativa ficam cinza.\n'
                           'Formas complexas no sdypy-EMA. Modos nodais na referência podem ser invisíveis.\n'+
                           '\n'.join(warnings[:8])+ ('\nMais alertas no relatório exportado.' if len(warnings) > 8 else ''))
        if result['modes']:
            self.table.selectRow(0)
            self.select_mode(0)
        else:
            self.view.shape = self.view.shape_imag = {}
            self.view.mode_label = 'Selecione polos no diagrama'
            self.components.setRowCount(0)
            self.result_tabs.setCurrentIndex(1)
        self.mac_page.set_modes(result['modes'])
        pairs = mac_pairs(self.mac_page.canvas.matrix, self.mac_page.threshold.value()) if result['modes'] else []
        self.mac_label.setText('Matriz MAC na aba MAC.' if not pairs else
                               f'Matriz MAC na aba MAC: {len(pairs)} par(es) de modos semelhantes (MAC ≥ '
                               f'{self.mac_page.threshold.value():.2f}).')
        self.coherence.set_from_result(result)
        estimator = (result.get('treatment') or {}).get('estimator', 'H1')
        self.comparison_legend.setText(f'FRF azul: medida ({estimator}) · laranja: ajustada')
        self.show_comparison()

    def select_mode(self, row, column=0):
        if self.result is None or row < 0:
            return
        mode = self.result['modes'][row]
        self.view.mode_label = f"Modo {row+1} · {mode['frequency_hz']:.3f} Hz · ζ = {100*mode['damping_ratio']:.3f}%"
        self.view.shape = mode['shape']
        self.view.shape_imag = mode.get('shape_imag', {})
        self.view.phase = 0
        self.view.update()
        self.components.setRowCount(len(self.session.config.points))
        for i, (name, *_) in enumerate(self.session.config.points):
            self.components.setItem(i, 0, QTableWidgetItem(name))
            self.components.setItem(i, 1, QTableWidgetItem(f"{mode['shape'][name]:+.5f}" if name in mode['shape'] else 'Sem estimativa'))
            self.components.setItem(i, 2, QTableWidgetItem(f"{mode.get('shape_imag', {}).get(name, 0):+.5f}" if name in mode['shape'] else 'Sem estimativa'))
        for name, value in mode.get('output_shape', {}).items():
            row = self.components.rowCount()
            self.components.insertRow(row)
            self.components.setItem(row, 0, QTableWidgetItem(name+' (saída; escala própria)'))
            self.components.setItem(row, 1, QTableWidgetItem(f'{value:+.5f}'))
            self.components.setItem(row, 2, QTableWidgetItem(f"{mode['output_shape_imag'][name]:+.5f}"))

    def show_comparison(self, *_):
        if self.result is None or self.point.currentIndex() < 0:
            return
        if self.point.currentIndex() == len(self.result['point_ids']):  # last item: the mean
            return self.show_average()
        self.frf_view.setEnabled(True)
        i = self.point.currentIndex()
        r = self.result
        maximum = r['settings']['fmax']
        treatment = r.get('treatment') or {'bandpass_enabled': self.session.config.bandpass_enabled,
                                            'high_cut_hz': self.session.config.high_cut}
        if treatment['bandpass_enabled']:
            maximum = min(maximum, treatment['high_cut_hz'])
        mask = (r['frequency'] >= r['settings']['fmin']) & (r['frequency'] <= maximum)
        x = r['frequency'][mask]
        view = self.frf_view.currentIndex()
        scale = self.magnitude_scale.currentText()
        measured_h = r['measured'][i, mask]
        coherence = r.get('coherence')
        keep = reliable_bins(measured_h, None if coherence is None else coherence[i, mask],
                             r['settings'].get('min_coherence', PHASE_COHERENCE_MIN))
        measured = frf_components(measured_h, view, keep, magnitude=scale)
        # The fit is continuous: unwrap it everywhere, then align it to the measured curve.
        fitted = frf_components(r['fitted'][i, mask], view, reference=measured[1][0], magnitude=scale)
        self.magnitude_scale.setEnabled(shows_magnitude(view))
        for canvas, title, (y, label, fixed), (fit, _, _), x_scale in zip(
                (self.comparison, self.comparison_secondary), self.comparison_labels, measured, fitted, self.comparison_x):
            title.setText(label)
            canvas.wrap_period = 360 if fixed == (-180, 180) else None
            canvas.times, canvas.values, canvas.model = x, y, fit
            canvas.x_range = (r['settings']['fmin'], maximum)
            canvas.log_x = x_scale.currentText() == 'Log'
            valid = np.r_[y[np.isfinite(y)], fit[np.isfinite(fit)]]
            low, high = (float(valid.min()), float(valid.max())) if len(valid) else (0, 1)
            margin = max((high-low)*.08, abs(high)*.01, 1e-12)
            canvas.y_range = fixed or (low-margin, high+margin)
            canvas.update()
        error = r['relative_fit_error'][self.point.currentText()]
        self.error_label.setText('Acelerância [(m/s²)/N] × Hz · erro complexo: '+(f'{error:.2%}' if error is not None else 'sem reconstrução'))

    def comparison_band(self):
        r = self.result
        maximum = r['settings']['fmax']
        treatment = r.get('treatment') or {'bandpass_enabled': self.session.config.bandpass_enabled,
                                            'high_cut_hz': self.session.config.high_cut}
        if treatment['bandpass_enabled']:
            maximum = min(maximum, treatment['high_cut_hz'])
        return r['settings']['fmin'], maximum

    def show_average(self):
        """Mean |H| of every FRF (measured and fitted) and the mean coherence."""
        r = self.result
        fmin, maximum = self.comparison_band()
        mask = (r['frequency'] >= fmin) & (r['frequency'] <= maximum)
        x = r['frequency'][mask]
        scale = self.magnitude_scale.currentText()
        measured, count = average_frf_magnitude(r['measured'][:, mask])
        fitted, _ = average_frf_magnitude(r['fitted'][:, mask])
        self.frf_view.setEnabled(False)  # the mean is a magnitude: no phase or real/imaginary view
        self.magnitude_scale.setEnabled(True)
        y, label = magnitude_values(measured, scale)
        fit, _ = magnitude_values(fitted, scale)
        n = len(r['point_ids'])
        curves = [(y, fit, f'Média de |H| de {n} FRFs — {label}', None)]
        coherence = r.get('coherence')
        if coherence is not None:
            from ads1800_app.modal_post import coherence_summary
            _, mean_coherence = coherence_summary(r['frequency'], coherence, r['point_ids'], [0]*n, fmin, maximum,
                                                  r['settings'].get('min_coherence', .9))
            curves.append((mean_coherence[mask], np.full(len(x), np.nan), 'Coerência média das FRFs', (0, 1.02)))
        else:
            curves.append((np.full(len(x), np.nan), np.full(len(x), np.nan), 'Coerência indisponível', (0, 1.02)))
        for canvas, title, (values, model, text, fixed), x_scale in zip(
                (self.comparison, self.comparison_secondary), self.comparison_labels, curves, self.comparison_x):
            title.setText(text)
            canvas.wrap_period = None
            canvas.times, canvas.values, canvas.model = x, values, model
            canvas.x_range = (fmin, maximum)
            canvas.log_x = x_scale.currentText() == 'Log'
            valid = np.r_[values[np.isfinite(values)], model[np.isfinite(model)]]
            low, high = (float(valid.min()), float(valid.max())) if len(valid) else (0, 1)
            margin = max((high-low)*.08, abs(high)*.01, 1e-12)
            canvas.y_range = fixed or (low-margin, high+margin)
            canvas.update()
        errors = [v for v in r['relative_fit_error'].values() if v is not None]
        partial = ' · alguns bins sem todas as FRFs' if np.any((count > 0) & (count < n)) else ''
        self.error_label.setText('Média dos módulos (indicador de modos; não é uma FRF física) · erro complexo médio: '
                                 + (f'{np.mean(errors):.2%}' if errors else 'sem reconstrução') + partial)

    def set_amplitude(self, value):
        self.view.amplitude = value/100
        self.view.update()

    def toggle_animation(self):
        self.view.playing = not self.view.playing
        self.pause.setText('Pausar animação' if self.view.playing else 'Animar modo')

    def make_report(self):
        if self.owner.busy or self.result is None or not self.result['modes']:
            return
        default = self.session.directory/f'relatorio_modal_{datetime.now():%Y%m%d_%H%M%S}.html'
        path, _ = QFileDialog.getSaveFileName(self, 'Salvar relatório modal', str(default), 'Relatório HTML (*.html)')
        if not path:
            return
        identification = 'MIMO' if self.identification.currentIndex() == 1 else 'MISO'
        reference = self.reference.currentIndex()
        session, result = self.session, self.result
        def generate():
            # Import inside the guarded worker: missing report files/dependencies
            # must never escape a Qt slot and terminate the application.
            from ads1800_app.modal_report_runner import generate_report_isolated
            return generate_report_isolated(session, result, path, identification, reference)
        self.summary.setText('Gerando relatório e figuras…')
        self.reporting = True
        self.owner.work(generate,
                        lambda output: self.summary.setText(f'Relatório salvo em {output}. Abra no navegador para visualizar ou imprimir em PDF.'))

    def save(self):
        if self.result is None:
            return
        try:
            directory = self.session.directory/f'pos_processamento_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}'
            # Include geometry so exported relative shapes remain self-contained.
            report = dict(self.result, geometry={'outline': self.session.config.outline,
                          'points': self.session.config.points,
                          'accelerometer': None if self.identification.currentIndex() == 1 else self.session.config.sensors[self.reference.currentIndex()]['position'],
                          'accelerometers': self.session.config.sensors},
                          identification='MIMO' if self.identification.currentIndex() == 1 else 'MISO',
                          reference_accelerometer=None if self.identification.currentIndex() == 1 else self.session.config.sensors[self.reference.currentIndex()],
                          bandpass={'enabled': self.result['treatment']['bandpass_enabled'],
                                    'low_hz': self.result['treatment']['low_cut_hz'], 'high_hz': self.result['treatment']['high_cut_hz'],
                                    'method': 'Butterworth SOS causal; protótipo ordem 4; antes do janelamento'}
                          if self.result.get('treatment') else
                          {'enabled': self.session.config.bandpass_enabled,
                           'low_hz': self.session.config.low_cut, 'high_hz': self.session.config.high_cut,
                           'method': 'Butterworth SOS causal; protótipo ordem 4; antes do janelamento'})
            export_results(report, directory)
            self.summary.setText(f'Resultados salvos em {directory}')
        except Exception as exc:
            self.owner.error(exc)
