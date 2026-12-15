"""Batch review of saved captures and treatment changes during a modal test."""
from dataclasses import replace

from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFormLayout, QGridLayout, QLabel, QMessageBox, QPushButton, QSpinBox,
    QTableWidgetItem)

from ads1800_app.modal import PROCESSING_KEYS
from ads1800_app.monitor_signal import StreamingBandpass

STATUS_COLORS = {'aceita': '#dcfce7', 'rejeitada': '#fee2e2', 'desabilitada': '#e5e7eb', 'pendente': '#fef9c3'}


def build_history_actions(owner, layout):
    """Multi-row selection (Ctrl/Shift) plus actions applied to every selected capture."""
    owner.history.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    owner.history.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    owner.history.itemSelectionChanged.connect(owner.refresh)
    hint = QLabel('Ctrl/Shift + clique seleciona várias batidas.')
    hint.setWordWrap(True)
    layout.addWidget(hint)
    grid = QGridLayout()
    owner.batch_buttons = {}
    for index, (key, text, tip) in enumerate([
            ('aceita', 'Aceitar selecionadas', 'Incluir nas médias do ponto.'),
            ('rejeitada', 'Rejeitar selecionadas', 'Batida ruim: excluída das médias, mantida no ensaio.'),
            ('desabilitada', 'Desabilitar selecionadas', 'Retira das médias sem julgar a qualidade; '
                                                         'reative com Aceitar.'),
            ('excluir', 'Excluir selecionadas…', 'Remove do ensaio; os arquivos vão para a subpasta excluidas/.'),
            ('ponto', 'Selecionar do ponto atual', 'Seleciona todas as capturas do ponto escolhido.')]):
        button = QPushButton(text)
        button.setToolTip(tip)
        button.clicked.connect(lambda _=False, k=key: batch_action(owner, k))
        grid.addWidget(button, index//2, index % 2)
        owner.batch_buttons[key] = button
    layout.addLayout(grid)


def fill_history(owner):
    owner.history.blockSignals(True)
    selected = {id(r) for r in selected_records(owner)}
    owner.history.clearSelection()
    owner.history.setRowCount(len(owner.session.records))
    italic = QFont()
    italic.setItalic(True)
    for row, record in enumerate(owner.session.records):
        values = [record['point'], record['status'], f"{record['peak_N']:.3g}", '; '.join(record['issues']) or 'Sem alertas']
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setBackground(QColor(STATUS_COLORS.get(record['status'], '#ffffff')))
            if record['status'] == 'desabilitada':
                item.setFont(italic)
            owner.history.setItem(row, col, item)
    owner.history.blockSignals(False)
    for row, record in enumerate(owner.session.records):
        if id(record) in selected:
            _add_row(owner, row)


def _add_row(owner, row):
    model = owner.history.selectionModel()
    index = owner.history.model().index(row, 0)
    model.select(index, model.SelectionFlag.Select | model.SelectionFlag.Rows)


def selected_records(owner):
    if not owner.session or owner.history.selectionModel() is None:
        return []
    rows = sorted({index.row() for index in owner.history.selectionModel().selectedRows()})
    return [owner.session.records[row] for row in rows if row < len(owner.session.records)]


def recording(owner):
    """A hit is being written by the trigger: records must not change underneath it."""
    return bool(owner.capture and owner.capture.pending is not None)


def refresh_actions(owner):
    if not hasattr(owner, 'batch_buttons'):
        return
    free = owner.session is not None and not owner.busy and not recording(owner)
    chosen = bool(selected_records(owner))
    for key, button in owner.batch_buttons.items():
        button.setEnabled(free and (chosen or key == 'ponto' and bool(owner.session and owner.session.records)))
    owner.processing_button.setEnabled(owner.session is not None and not owner.busy and
                                       not (owner.capture and owner.capture.armed))


def batch_action(owner, key):
    if owner.session is None or owner.busy or recording(owner):
        return
    if key == 'ponto':
        owner.history.clearSelection()
        for row, record in enumerate(owner.session.records):
            if record['point'] == owner.point.currentText():
                _add_row(owner, row)
        return
    records = selected_records(owner)
    if not records:
        return
    try:
        if key == 'excluir':
            answer = QMessageBox.question(
                owner, 'Excluir batidas',
                f'Excluir {len(records)} batida(s) do ensaio? Elas deixam as médias e a lista; '
                'os arquivos são movidos para a subpasta "excluidas" do ensaio.')
            if answer != QMessageBox.StandardButton.Yes:
                return
            owner.session.delete(records)
            if owner.pending is not None and any(owner.pending is r for r in records):
                owner.pending = None
            notice = f'{len(records)} batida(s) excluída(s); arquivos em excluidas/.'
        else:
            owner.session.set_status(records, key)
            # A revisited (already decided) capture no longer blocks the trigger.
            if owner.pending is not None and (any(owner.pending is r for r in records) or owner.pending['status'] != 'pendente'):
                owner.pending = None
            notice = f'{len(records)} batida(s) marcada(s) como {key}. Médias e FRFs atualizadas.'
    except Exception as exc:
        owner.error(exc)
        return
    owner.post.invalidate()
    if key == 'excluir':
        owner.history.clearSelection()
    owner.update_history()
    owner.results()
    owner.status.setText(notice)
    owner.refresh()


class ProcessingDialog(QDialog):
    """Treatment of already acquired signals; acquisition timing is fixed by the test."""
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Tratamento dos sinais durante o ensaio')
        self.setMinimumWidth(560)
        form = QFormLayout(self)
        note = QLabel('Filtro, janelas e meta de médias podem mudar a qualquer momento do ensaio. '
                      'Todas as batidas salvas são reprocessadas a partir dos sinais originais; '
                      'estados (aceita/rejeitada/desabilitada) são mantidos e os alertas recalculados. '
                      f'Taxa ({config.sample_rate:g} Hz), duração ({config.duration:g} s) e pré-trigger '
                      f'({config.pretrigger:g} s) são da aquisição e não mudam.')
        note.setWordWrap(True)
        note.setMinimumHeight(note.heightForWidth(520))
        form.addRow(note)
        self.bandpass = QCheckBox('Aplicar filtro passa-banda')
        self.bandpass.setChecked(config.bandpass_enabled)
        form.addRow(self.bandpass)
        nyquist = config.sample_rate/2
        self.low_cut = self._number(config.low_cut, .0001, nyquist, 4)
        self.high_cut = self._number(config.high_cut, .0001, nyquist, 4)
        for box in (self.low_cut, self.high_cut):
            box.setEnabled(config.bandpass_enabled)
            self.bandpass.toggled.connect(box.setEnabled)
        form.addRow('Corte inferior [Hz]', self.low_cut)
        form.addRow(f'Corte superior [Hz] (< {nyquist:g})', self.high_cut)
        self.force_window = QComboBox()
        self.force_window.addItems(['Força', 'Tukey adaptativa', 'Retangular', 'Hann'])
        self.force_window.setCurrentText(config.force_window)
        form.addRow('Janela do martelo', self.force_window)
        self.force_width = self._number(config.force_width, 1/config.sample_rate, config.duration, 6)
        form.addRow('Janela de força após trigger / busca do contato [s]', self.force_width)
        self.force_taper = self._number(config.force_taper, 0, 1, 3)
        self.force_taper.setToolTip('Tukey adaptativa: fração do contato em transição cosseno '
                                    '(0 = retangular entre os cruzamentos por zero; 1 = Hann).')
        form.addRow('Alfa da Tukey adaptativa', self.force_taper)
        self.response_window = QComboBox()
        self.response_window.addItems(['Exponencial', 'Retangular', 'Hann'])
        self.response_window.setCurrentText(config.response_window)
        form.addRow('Janela da resposta', self.response_window)
        self.exponential_end = self._number(config.exponential_end, .0001, 1, 6)
        form.addRow('Resíduo da exponencial (1 = sem atenuação)', self.exponential_end)
        self.averages = QSpinBox()
        self.averages.setRange(2, 10000)
        self.averages.setValue(config.averages)
        form.addRow('Meta de batidas aceitas por ponto', self.averages)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('Aplicar e reprocessar')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    @staticmethod
    def _number(value, low, high, decimals):
        box = QDoubleSpinBox()
        box.setDecimals(decimals)
        box.setRange(low, high)
        box.setValue(value)
        return box

    def values(self):
        return dict(bandpass_enabled=self.bandpass.isChecked(), low_cut=self.low_cut.value(),
                    high_cut=self.high_cut.value(), force_window=self.force_window.currentText(),
                    force_width=self.force_width.value(), force_taper=self.force_taper.value(), response_window=self.response_window.currentText(),
                    exponential_end=self.exponential_end.value(), averages=self.averages.value())


def configure_processing(owner):
    if owner.session is None or owner.busy or owner.capture and owner.capture.armed:
        return
    dialog = ProcessingDialog(owner.session.config, owner)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        apply_processing(owner, dialog.values())


def apply_processing(owner, values):
    """Validate on the UI thread, reprocess in the background, then refresh everything."""
    session = owner.session
    changes = {k: v for k, v in values.items() if getattr(session.config, k) != v}
    if not changes:
        return
    try:
        replace(session.config, **changes).validate()
    except Exception as exc:
        owner.error(exc)
        return
    owner.post.invalidate()
    owner.status.setText(f'Reprocessando {len(session.records)} batida(s) com o novo tratamento…')

    def done(_):
        if owner.session is not session:
            return
        c = session.config
        if owner.capture:
            owner.capture.config = replace(owner.capture.config, **{k: getattr(c, k) for k in PROCESSING_KEYS})
        if owner.live_filter is not None or c.bandpass_enabled:
            channels = 1+len(c.sensors)
            owner.live_filter = StreamingBandpass(c.sample_rate, c.low_cut, c.high_cut, channels) if c.bandpass_enabled else None
        if not owner.setup_study:
            # Keep the form coherent for the next test (the assistant keeps its own values).
            for key in ('force_window', 'response_window'):
                owner.fields[key].setCurrentText(getattr(c, key))
            for key in ('force_width', 'exponential_end', 'low_cut', 'high_cut', 'force_taper'):
                owner.fields[key].setValue(getattr(c, key))
            owner.bandpass.setChecked(c.bandpass_enabled)
            owner.averages.setValue(c.averages)
        owner.post.set_session(session)
        owner.update_history()
        owner.results()
        record = owner.pending if owner.pending is not None else (session.records[-1] if session.records else None)
        if record is not None:
            owner.show_hit(record)
        filtro = f'passa-banda {c.low_cut:g}–{c.high_cut:g} Hz' if c.bandpass_enabled else 'sem passa-banda'
        owner.status.setText(f'Tratamento atualizado ({filtro}; janelas {c.force_window}/{c.response_window}; '
                             f'meta {c.averages}). Batidas reprocessadas; arme para continuar.')
        if owner.automatic.isChecked() and owner.controller and owner.controller.running and owner.pending is None:
            owner.arm()
    owner.work(lambda: session.update_processing(**changes), done)
