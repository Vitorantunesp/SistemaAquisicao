"""Per-plot axis scale selectors shown in each plot's header."""
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel

X_SCALES = ['Linear', 'Log']
Y_LOG_SCALES = ['Linear', 'Log']


def axis_combo(options, tip):
    combo = QComboBox()
    combo.addItems(options)
    combo.setToolTip(tip)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    return combo


def plot_header(label, y=None, x=None, extra=None):
    """Title on the left, then an optional extra widget and the 'y:' and 'x:' selectors."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(label, 1)
    if extra is not None:
        row.addWidget(extra)
    for name, combo in (('y:', y), ('x:', x)):
        if combo is not None:
            row.addWidget(QLabel(name))
            row.addWidget(combo)
    return row


def frequency_combo(callback):
    combo = axis_combo(X_SCALES, 'Eixo de frequência: linear ou logarítmico (décadas; começa no primeiro bin acima de 0 Hz).')
    combo.currentIndexChanged.connect(callback)
    return combo
