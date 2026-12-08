"""Movable selections for OD profiles."""

import pyqtgraph as pg
from PyQt5.QtCore import Qt, pyqtSignal


PROFILE_COLORS = ("#ffd166", "#54deed", "#ff8fc2", "#a3f07b", "#afadff", "#ff9b69")


class ProfileRegion(pg.LinearRegionItem):
    """A draggable band that offers a context menu on its fill and edges."""

    menu_requested = pyqtSignal(object, object, object)

    def __init__(self, number, axis, limits):
        self.axis = axis
        self.number = number
        color_index = (number - 1) * 2 + axis
        self.color = (PROFILE_COLORS[color_index] if color_index < len(PROFILE_COLORS)
                      else pg.hsvColor((0.618 * color_index) % 1, sat=0.55).name())
        fill = pg.mkColor(self.color)
        fill.setAlpha(44)
        hover = pg.mkColor(self.color)
        hover.setAlpha(80)
        super().__init__(limits, orientation="vertical" if axis == 0 else "horizontal",
                         brush=fill, hoverBrush=hover, pen=pg.mkPen(self.color))
        self.setZValue(10 + axis + (number - 1) * 2)
        for line in self.lines:
            line.sigClicked.connect(self.line_clicked)

    @property
    def name(self):
        return f"{'Band' if self.axis == 0 else 'Window'} {self.number}"

    @property
    def legend_label(self):
        low, high = self.getRegion()
        return f"{self.name}: {low:.1f}–{high:.1f} {'nm' if self.axis == 0 else 's'}"

    def mouseClickEvent(self, event):
        if self.moving or event.button() != Qt.RightButton:
            super().mouseClickEvent(event)
            return
        event.accept()
        self.menu_requested.emit(self, event.screenPos().toPoint(), event.scenePos())

    def hoverEvent(self, event):
        if not event.isExit():
            event.acceptClicks(Qt.RightButton)
        super().hoverEvent(event)

    def line_clicked(self, line, event):
        if not line.moving:
            self.mouseClickEvent(event)


class ProfileViewBox(pg.ViewBox):
    """Route right clicks to the topmost region even without a prior hover event."""

    def __init__(self, regions_at):
        super().__init__()
        self.regions_at = regions_at

    def mouseClickEvent(self, event):
        if event.button() == Qt.RightButton:
            regions = self.regions_at(self.mapSceneToView(event.scenePos()))
            if regions:
                max(regions, key=lambda region: region.zValue()).mouseClickEvent(event)
                return
        super().mouseClickEvent(event)
