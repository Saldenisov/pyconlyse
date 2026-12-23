"""Display the irradiation state recorded by the operator."""

from math import pi, sin

from PyQt5.QtCore import QAbstractAnimation, QRectF, QSize, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QToolButton


class IrradiationButton(QToolButton):
    """A steady gray trefoil when off and a pulsing red trefoil when on."""

    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setIconSize(QSize(26, 26))
        self.pulse = QVariantAnimation(self, duration=1400, loopCount=-1)
        self.pulse.setStartValue(0.0)
        self.pulse.setEndValue(1.0)
        self.pulse.valueChanged.connect(self.update_icon)
        self.set_state(False, False)

    def set_state(self, has_run, irradiating):
        active = has_run and irradiating
        self.setChecked(active)
        state = "Radiation present" if active else "Radiation absent" if has_run else "Irradiation marker"
        self.setAccessibleName(state)
        self.setToolTip(f"{state}. Record the state of the external irradiation source.")
        if active:
            if self.pulse.state() != QAbstractAnimation.Running:
                self.update_icon()
                self.pulse.start()
        else:
            self.pulse.stop()
            self.update_icon()

    def update_icon(self, phase=0.0):
        active = self.isChecked()
        glow = sin(pi * phase)
        color = QColor("#d83432" if active else "#777c82")
        pixmap = QPixmap(52, 52)
        pixmap.setDevicePixelRatio(2)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        if active:
            ring = QColor(color)
            ring.setAlpha(int(70 + 135 * glow))
            painter.setPen(QPen(ring, 1.6))
            radius = 10.1 + 1.8 * glow
            painter.drawEllipse(QRectF(13 - radius, 13 - radius, 2 * radius, 2 * radius))
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        for start in (60, 180, 300):
            painter.drawPie(QRectF(5.5, 5.5, 15, 15), start * 16, 60 * 16)
        painter.setCompositionMode(QPainter.CompositionMode_Clear)
        painter.drawEllipse(QRectF(9.7, 9.7, 6.6, 6.6))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.drawEllipse(QRectF(11, 11, 4, 4))
        painter.end()
        icon = QIcon(pixmap)
        icon.addPixmap(pixmap, QIcon.Normal, QIcon.On)
        self.setIcon(icon)
