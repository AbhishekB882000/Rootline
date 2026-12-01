"""Live trend chart (QtCharts): one line per parameter over a sliding time window."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCharts import QChart, QChartView, QDateTimeAxis, QLineSeries, QValueAxis
from PySide6.QtCore import QDateTime, QMargins, QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QLabel, QStackedLayout, QWidget

from .. import config
from ..params import Param
from ..telemetry import Telemetry
from .theme import CHART, TOKENS, chart_color, ui_font
from .widgets import Card, muted_label


LEGEND_COLUMNS = 3


def _ms(at: datetime) -> float:
    return at.timestamp() * 1000.0


def window_label(seconds: int) -> str:
    return f"{seconds // 60} min" if seconds >= 60 else f"{seconds} s"


class TrendChart(Card):
    def __init__(self, title: str, params: tuple[Param, ...], unit_label: str,
                 right_params: tuple[Param, ...] = (), right_label: str = "",
                 parent: QWidget | None = None) -> None:
        """``right_params`` are drawn against their own axis on the right (a very different scale)."""
        super().__init__(title, parent=parent)
        self._params = (*params, *right_params)
        self._window_s = config.DEFAULT_TREND_WINDOW_S

        self._window = QComboBox()
        for seconds in config.TREND_WINDOWS_S:
            self._window.addItem(window_label(seconds), seconds)
        self._window.setCurrentIndex(config.TREND_WINDOWS_S.index(config.DEFAULT_TREND_WINDOW_S))
        self._window.currentIndexChanged.connect(self._on_window)
        self.header.addWidget(muted_label("Window"))
        self.header.addWidget(self._window)

        chart = QChart()
        chart.setBackgroundRoundness(0)
        chart.setMargins(QMargins(4, 4, 4, 4))
        chart.legend().hide()  # the checkboxes below are the legend
        self._x = QDateTimeAxis()
        self._x.setFormat("HH:mm:ss")
        self._y = QValueAxis()
        self._y.setTitleText(unit_label)
        self._value_axes = [self._y]
        chart.addAxis(self._x, Qt.AlignmentFlag.AlignBottom)
        chart.addAxis(self._y, Qt.AlignmentFlag.AlignLeft)
        if right_params:
            right = QValueAxis()
            right.setTitleText(right_label)
            right.setLabelFormat("%.0f")
            right.setGridLineVisible(False)
            chart.addAxis(right, Qt.AlignmentFlag.AlignRight)
            self._value_axes.append(right)
        for axis in (self._x, *self._value_axes):
            axis.setLabelsFont(ui_font(10))
        for axis in self._value_axes:
            axis.setTitleFont(ui_font(10))

        self._series: list[QLineSeries] = []
        self._series_axes: list[QValueAxis] = []
        self._boxes: list[QCheckBox] = []
        legend = QGridLayout()  # wraps into rows so the chart never forces a wide window
        legend.setHorizontalSpacing(14)
        legend.setVerticalSpacing(4)
        for index, param in enumerate(self._params):
            series = QLineSeries()
            series.setName(param.label)
            series.setPointsVisible(True)  # a single reading is still visible
            series.setMarkerSize(5)
            chart.addSeries(series)
            value_axis = self._value_axes[-1] if index >= len(params) else self._y
            series.attachAxis(self._x)
            series.attachAxis(value_axis)
            self._series.append(series)
            self._series_axes.append(value_axis)
            unit = f" ({param.unit})" if param.unit else ""
            box = QCheckBox(f"{param.label}{unit}")
            box.setChecked(True)
            box.setToolTip(" → ".join(s.label for s in param.sources))
            box.toggled.connect(series.setVisible)
            box.toggled.connect(lambda _on: self._rescale())
            legend.addWidget(box, index // LEGEND_COLUMNS, index % LEGEND_COLUMNS)
            self._boxes.append(box)
        legend.setColumnStretch(LEGEND_COLUMNS, 1)

        view = QChartView(chart)
        view.setRenderHint(QPainter.RenderHint.Antialiasing)
        view.setMinimumHeight(220)
        view.setStyleSheet("background: transparent; border: none;")
        self._chart = chart

        self._empty = QLabel("Waiting for data - connect a port or open a log.")
        self._empty.setObjectName("Muted")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        holder = QWidget()
        self._stack = QStackedLayout(holder)
        self._stack.addWidget(self._empty)
        self._stack.addWidget(view)
        self.body.addWidget(holder, 1)
        self.body.addLayout(legend)
        self._has_data = False
        self.apply_theme()

    def apply_theme(self) -> None:
        """Colours from the current theme mode (charts don't follow the stylesheet)."""
        text, grid = QColor(str(CHART["text"])), QColor(str(CHART["grid"]))
        self._chart.setBackgroundBrush(QBrush(QColor(TOKENS["surface"])))
        for axis in (self._x, *self._value_axes):
            axis.setLabelsColor(text)
            axis.setGridLineColor(grid)
            axis.setLinePenColor(grid)
        for axis in self._value_axes:
            axis.setTitleBrush(QBrush(text))
        for index, (series, box) in enumerate(zip(self._series, self._boxes)):
            color = chart_color(index)
            series.setPen(QPen(QColor(color), 2))
            box.setStyleSheet(f"QCheckBox {{ color: {color}; font-weight: 600; }}")

    def _on_window(self) -> None:
        self._window_s = int(self._window.currentData())

    def refresh(self, telemetry: Telemetry, now: datetime) -> None:
        start = now.timestamp() - self._window_s
        any_points = False
        for param, series in zip(self._params, self._series):
            points: list[QPointF] = []
            for source in param.sources:  # first source that has history
                history = telemetry.series(source.block, source.key)
                if history:
                    points = [QPointF(_ms(p.at), p.value) for p in history if p.at.timestamp() >= start]
                    break
            series.replace(points)
            any_points = any_points or bool(points)
        if any_points != self._has_data:
            self._has_data = any_points
            self._stack.setCurrentIndex(1 if any_points else 0)
        self._x.setRange(QDateTime.fromMSecsSinceEpoch(int(start * 1000)),
                         QDateTime.fromMSecsSinceEpoch(int(now.timestamp() * 1000)))
        self._rescale()

    def _rescale(self) -> None:
        for axis in self._value_axes:
            values = [p.y() for s, a in zip(self._series, self._series_axes) if a is axis and s.isVisible()
                      for p in s.points()]
            if not values:
                axis.setRange(0, 1)
                continue
            low, high = min(values), max(values)
            span = high - low
            pad = span * 0.1 if span else max(abs(high) * 0.1, 0.05)
            axis.setRange(low - pad, high + pad)
