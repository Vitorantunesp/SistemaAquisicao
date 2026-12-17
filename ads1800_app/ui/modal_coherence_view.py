"""Coherence review in post-processing: every FRF, its statistics and weak bands."""
from dataclasses import replace

import numpy as np
from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QLabel, QPushButton, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ads1800_app.modal_post import PostSettings, coherence_summary, export_coherence, prepare_data
from ads1800_app.ui.plots import ChannelCanvas, envelope_indices


class CoherenceCanvas(ChannelCanvas):
    """Selected curve in color, the other FRFs in light gray, threshold dashed."""
    def __init__(self):
        super().__init__('#2563eb')
        self.x_label = 'Frequência [Hz]'
        self.y_range = (0, 1.02)
        self.background = []
        self.threshold = None
        self.empty_message = 'Calcule os modos ou clique em Atualizar coerências.'

    def paint_signal_region(self, painter):
        rect = self.plot_rect()
        y0, y1 = self.y_range
        painter.setPen(QPen(QColor(148, 163, 184, 120), 1))
        for curve in self.background:
            if len(curve) != len(self.times):
                continue
            points = QPolygonF()
            for i in envelope_indices(curve, max(1, int(rect.width()))):
                if not np.isfinite(curve[i]) or (self._log_active() and self.times[i] <= 0):
                    painter.drawPolyline(points)
                    points = QPolygonF()
                    continue
                points.append(QPointF(self.x_to_px(self.times[i], rect),
                                      rect.bottom()-(curve[i]-y0)/(y1-y0)*rect.height()))
            painter.drawPolyline(points)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.threshold is None:
            return
        p = QPainter(self)
        rect = self.plot_rect()
        p.setClipRect(rect)
        p.setPen(QPen(QColor('#ea580c'), 1, Qt.PenStyle.DashLine))
        y = rect.bottom()-(self.threshold-self.y_range[0])/(self.y_range[1]-self.y_range[0])*rect.height()
        p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))


class CoherencePage(QWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.data = None  # frequency, coherence rows, names, counts, origin text
        self.signature = None  # inputs of directly computed data; None for fit results
        self.rows = []
        self.mean = np.array([])
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.update_button = QPushButton('Atualizar coerências')
        self.update_button.setToolTip('Recalcula as FRFs das batidas aceitas com a faixa, exponencial e acelerômetro '
                                      'escolhidos, sem ajustar modos. Inclui pontos com uma batida (sem coerência).')
        self.update_button.clicked.connect(self.compute)
        controls.addWidget(self.update_button)
        self.log_x = QCheckBox('Frequência em escala log')
        self.log_x.toggled.connect(self.show_selected)
        controls.addWidget(self.log_x)
        self.export_button = QPushButton('Exportar coerências…')
        self.export_button.clicked.connect(self.export)
        controls.addWidget(self.export_button)
        controls.addStretch()
        layout.addLayout(controls)
        self.origin = QLabel('Sem coerências calculadas.')
        self.origin.setWordWrap(True)
        layout.addWidget(self.origin)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(['FRF', 'Batidas', 'Mínima', 'Média', '% ≥ limite', 'Nos modos'])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.currentCellChanged.connect(lambda *_: self.show_selected())
        splitter.addWidget(self.table)
        bottom = QWidget()
        box = QVBoxLayout(bottom)
        box.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel('Coerência × frequência')
        box.addWidget(self.title)
        self.canvas = CoherenceCanvas()
        box.addWidget(self.canvas, 1)
        self.detail = QLabel('Linha laranja: coerência mínima do pós-processamento. Cinza: demais FRFs.')
        self.detail.setWordWrap(True)
        box.addWidget(self.detail)
        splitter.addWidget(bottom)
        splitter.setSizes([220, 380])
        layout.addWidget(splitter, 1)

    # Data sources -----------------------------------------------------------
    def source_signature(self):
        panel = self.panel
        if panel.session is None:
            return None
        return (id(panel.session), tuple((r['file'], r['status']) for r in panel.session.records),
                panel.fields['exponential_end'].value(), tuple(sorted(panel.treatment_values().items())),
                panel.identification.currentIndex(), panel.reference.currentIndex())

    def on_invalidate(self):
        """Band or limit changes re-analyse; different hits, window or sensors clear."""
        if self.data is not None and self.signature is not None and self.signature == self.source_signature():
            self.analyse()
        else:
            self.clear()

    def clear(self, message='Resultados desatualizados. Calcule os modos ou clique em Atualizar coerências.'):
        self.data = None
        self.signature = None
        self.rows = []
        self.table.setRowCount(0)
        self.canvas.times = self.canvas.values = np.array([])
        self.canvas.background = []
        self.canvas.update()
        self.origin.setText(message)
        self.export_button.setEnabled(False)

    def set_from_result(self, result):
        """Exactly the FRFs and coherence used by the identification."""
        names = list(result['point_ids'])
        sources = result.get('source_records', [])
        pairs = {f"{p['output']} ← {p['input']}": (p['output'], p['input']) for p in result.get('frf_pairs', [])}
        counts = []
        for name in names:
            output, point = pairs.get(name, (None, name))
            counts.append(sum(1 for s in sources if s['point'] == point and (output is None or s.get('accelerometer') == output)))
        if not pairs and sources:
            # MISO: sources belong to one accelerometer, counted once per hit.
            counts = [sum(1 for s in sources if s['point'] == name) for name in names]
        self.data = (np.asarray(result['frequency']), np.asarray(result['coherence']), names, counts,
                     f"FRFs usadas no ajuste ({result.get('identification', 'MISO')}).")
        self.signature = None
        self.analyse()

    def compute(self):
        panel = self.panel
        if panel.session is None or panel.owner.busy:
            return
        try:
            settings = panel.settings()
            settings.validate(panel.session.config.sample_rate/2)
        except Exception as exc:
            panel.owner.error(exc)
            return
        session = panel.session
        mimo = panel.identification.currentIndex() == 1
        sensors = range(len(session.config.sensors)) if mimo else [max(0, panel.reference.currentIndex())]
        # Diagnostic of every point, including those left out of the fit.
        relaxed = replace(settings, min_hits=1, excluded_points=())
        signature = self.source_signature()

        def work():
            frequency, rows, names, counts = None, [], [], []
            for sensor in sensors:
                data = prepare_data(session, relaxed, sensor)
                frequency = data.frequency
                prefix = f"{session.config.sensors[sensor]['name']} ← " if mimo else ''
                rows.extend(data.coherence)
                names.extend(prefix+p for p in data.point_ids)
                counts.extend(data.counts)
            label = 'todos os acelerômetros' if mimo else session.config.sensors[sensors[0]]['name']
            return frequency, np.asarray(rows), names, counts, f'Batidas aceitas atuais · {label} · sem ajuste modal.'

        def done(data):
            if panel.session is session:
                self.data = data
                self.signature = signature
                self.analyse()
        self.origin.setText('Calculando coerências das batidas aceitas…')
        panel.owner.work(work, done)

    # Analysis and display -----------------------------------------------------
    def analyse(self):
        if self.data is None:
            return
        frequency, coherence, names, counts, origin = self.data
        fields = self.panel.fields
        fmin, fmax, threshold = fields['fmin'].value(), fields['fmax'].value(), fields['min_coherence'].value()
        modes = [m['frequency_hz'] for m in (self.panel.result or {}).get('modes', [])]
        self.rows, self.mean = coherence_summary(frequency, coherence, names, counts, fmin, fmax, threshold, modes)
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows)+1)
        overall = [r['fraction_ok'] for r in self.rows if r['fraction_ok'] is not None]
        band = (frequency >= fmin) & (frequency <= fmax)
        mean_band = self.mean[band][np.isfinite(self.mean[band])]
        first = ['Todas (média)', str(sum(counts)),
                 f'{mean_band.min():.3f}' if len(mean_band) else '—', f'{mean_band.mean():.3f}' if len(mean_band) else '—',
                 f'{np.mean(overall):.0%}' if overall else '—', '']
        for col, value in enumerate(first):
            self.table.setItem(0, col, QTableWidgetItem(value))
        for row, item in enumerate(self.rows, 1):
            weak = item['fraction_ok'] is not None and item['fraction_ok'] < .8
            values = [item['name'], str(item['hits']),
                      '—' if item['min'] is None else f"{item['min']:.3f}",
                      '—' if item['mean'] is None else f"{item['mean']:.3f}",
                      'sem coerência (<2 batidas)' if item['fraction_ok'] is None else f"{item['fraction_ok']:.0%}",
                      '; '.join('—' if v is None else f'{v:.2f}' for v in item['at_modes']) or '—']
            for col, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if weak or any(v is not None and v < threshold for v in item['at_modes']):
                    cell.setBackground(QColor('#fee2e2'))
                self.table.setItem(row, col, cell)
        self.table.blockSignals(False)
        self.origin.setText(f'{origin} Faixa {fmin:g}–{fmax:g} Hz, limite {threshold:.2f}. '
                            'Vermelho: menos de 80% da faixa acima do limite ou modo abaixo do limite.')
        self.export_button.setEnabled(True)
        self.table.selectRow(min(1, len(self.rows)))
        self.show_selected()

    def show_selected(self):
        if self.data is None:
            return
        frequency, coherence, names, _, _ = self.data
        fields = self.panel.fields
        fmin, fmax = fields['fmin'].value(), fields['fmax'].value()
        row = max(0, self.table.currentRow())
        band = (frequency >= fmin) & (frequency <= fmax)
        curve = self.mean if row == 0 else coherence[row-1]
        self.canvas.log_x = self.log_x.isChecked()
        self.canvas.times, self.canvas.values = frequency[band], np.asarray(curve)[band]
        self.canvas.background = [np.asarray(c)[band] for i, c in enumerate(coherence) if i != row-1]
        self.canvas.x_range = (fmin, fmax)
        self.canvas.y_range = (0, 1.02)
        self.canvas.threshold = fields['min_coherence'].value()
        self.canvas.frequency_markers = [m['frequency_hz'] for m in (self.panel.result or {}).get('modes', [])]
        self.canvas.update()
        if row == 0:
            self.title.setText('Coerência média de todas as FRFs × frequência')
            self.detail.setText('Média simples dos bins disponíveis. Selecione uma FRF para ver suas faixas fracas.')
            return
        item = self.rows[row-1]
        self.title.setText(f"Coerência — {item['name']} ({item['hits']} batida{'s' if item['hits'] != 1 else ''})")
        if item['fraction_ok'] is None:
            self.detail.setText('Coerência indisponível: são necessárias pelo menos duas batidas aceitas.')
            return
        bands = item['low_bands']
        text = ', '.join(f'{a:.4g}–{b:.4g} Hz' for a, b in bands[:12]) + (' …' if len(bands) > 12 else '')
        self.detail.setText((f'Faixas abaixo do limite: {text}.' if bands else 'Toda a faixa disponível está acima do limite.')
                            + f" Bins com coerência: {item['available_bins']} de {item['band_bins']}. "
                            'Coerência baixa em antirressonâncias é esperada; nos picos indica ruído, '
                            'não linearidade ou batidas inconsistentes.')

    def export(self):
        if self.data is None:
            return
        frequency, coherence, names, _, _ = self.data
        default = str(self.panel.session.directory/'coerencias.csv') if self.panel.session else 'coerencias.csv'
        path, _ = QFileDialog.getSaveFileName(self, 'Exportar coerências', default, 'CSV (*.csv)')
        if path:
            try:
                export_coherence(path, frequency, coherence, names)
                self.origin.setText(f'Coerências exportadas para {path}.')
            except Exception as exc:
                self.panel.owner.error(exc)

    def refresh(self, busy):
        self.update_button.setEnabled(self.panel.session is not None and not busy)
        self.export_button.setEnabled(self.data is not None and not busy)
