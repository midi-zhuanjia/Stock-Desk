# -*- coding: utf-8 -*-
"""K 线图（币安风格）：绿涨红跌、无均线/成交量、十字光标、可拖动到最新一根"""
import math
from datetime import datetime

import pyqtgraph as pg
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QPainter, QPen, QPicture
from PyQt6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QSizePolicy,
                             QToolButton, QVBoxLayout, QWidget)

import config
from core.datasource.registry import registry
from core.fmt import fmt_price
from core.models import Candle
from core.workers import run_async

pg.setConfigOptions(antialias=True, useOpenGL=False)

# 币安配色
UP = "#0ecb81"
DOWN = "#f6465d"
BG = "#161a1e"
GRID = "#1e2329"
AXIS = "#2b3139"
TEXT = "#848e9c"
LAST_BG = "#2b3139"

_INTERVAL_LABEL = {"1m": "1分", "5m": "5分", "15m": "15分",
                   "1h": "1小时", "1d": "日线", "1wk": "周线"}


class CandlestickItem(pg.GraphicsObject):
    """币安风格蜡烛：细影线 + 实心矩形实体"""

    def __init__(self):
        super().__init__()
        self.picture = QPicture()
        self._rect = QRectF()

    def set_data(self, candles: list[Candle]):
        up, down = QColor(UP), QColor(DOWN)
        pic = QPicture()
        p = QPainter(pic)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        half = 0.48     # 实体半宽（间隙再减半，接近交易所效果）
        gap_pen = QPen(QColor(BG))
        gap_pen.setCosmetic(True)
        gap_pen.setWidth(1)

        if candles:
            hi = max(c.high for c in candles)
            lo = min(c.low for c in candles)
            eps = max((hi - lo) * 0.0008, 1e-8)

            for i, c in enumerate(candles):
                color = up if c.close >= c.open else down
                wick_pen = QPen(color)
                wick_pen.setCosmetic(True)
                wick_pen.setWidth(1)
                p.setPen(wick_pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawLine(QPointF(i, c.low), QPointF(i, c.high))

                top = min(c.open, c.close)
                body_h = max(abs(c.close - c.open), eps)
                # 背景色细边框，保证高密度下蜡烛之间也有缝隙感
                p.setPen(gap_pen)
                p.setBrush(QBrush(color))
                p.drawRect(QRectF(i - half, top, half * 2, body_h))
        p.end()

        self.picture = pic
        self._rect = pic.boundingRect()
        self.informViewBoundsChanged()
        self.update()

    def paint(self, p, *args):
        p.drawPicture(0, 0, self.picture)

    def boundingRect(self):
        return QRectF(self._rect)


class DatetimeAxis(pg.AxisItem):
    """X 轴显示日期/时间"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timestamps: list[int] = []
        self.fmt = "%m-%d"

    def set_data(self, timestamps: list[int], fmt: str):
        self.timestamps = timestamps
        self.fmt = fmt

    def tickStrings(self, values, scale, spacing):
        out = []
        for v in values:
            i = int(round(v))
            if 0 <= i < len(self.timestamps):
                out.append(datetime.fromtimestamp(self.timestamps[i]).strftime(self.fmt))
            else:
                out.append("")
        return out


class ChartWidget(QWidget):
    dataLoaded = pyqtSignal(str, str, int)   # symbol, interval, 根数
    errorOccurred = pyqtSignal(str)

    def __init__(self, symbol: str = "", parent=None):
        super().__init__(parent)
        self.symbol = symbol
        self.interval = config.默认周期
        self.candles: list[Candle] = []
        self._seq = 0
        self._view_key: tuple[str, str] | None = None
        self._updating_y = False

        self._build_ui()

    # ---------------- UI ----------------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 4)
        root.setSpacing(4)

        bar = QHBoxLayout()
        bar.setSpacing(4)

        self._btn_group = QButtonGroup(self)
        self._btn_group.setExclusive(True)
        for iv in config.周期列表:
            b = QToolButton()
            b.setText(_INTERVAL_LABEL.get(iv, iv))
            b.setCheckable(True)
            b.setChecked(iv == self.interval)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, _iv=iv: self.set_interval(_iv))
            self._btn_group.addButton(b)
            bar.addWidget(b)

        bar.addStretch(1)
        self.info = QLabel("—")
        self.info.setStyleSheet(f"color:{TEXT};")
        bar.addWidget(self.info)
        root.addLayout(bar)

        self.xaxis = DatetimeAxis(orientation="bottom")
        self.xaxis.setPen(pg.mkPen(AXIS))
        self.xaxis.setTextPen(pg.mkPen(TEXT))

        self.plot = pg.PlotWidget(axisItems={"bottom": self.xaxis})
        self.plot.setMenuEnabled(False)
        self.plot.hideButtons()
        self.plot.showGrid(x=True, y=True, alpha=0.10)
        self.plot.setMouseEnabled(x=True, y=False)
        self.plot.setStyleSheet(f"border:none; background:{BG};")

        self.plot.showAxis("right")
        self.plot.hideAxis("left")
        for name in ("right", "bottom"):
            ax = self.plot.getAxis(name)
            ax.setPen(pg.mkPen(AXIS))
            ax.setTextPen(pg.mkPen(TEXT))

        self.candle_item = CandlestickItem()
        self.plot.addItem(self.candle_item)

        self.vb = self.plot.getViewBox()
        self.vb.setBackgroundColor(BG)
        self.vb.sigXRangeChanged.connect(self._on_xrange_changed)

        # 最新价线 + 标签
        self.last_line = pg.InfiniteLine(
            angle=0, movable=False,
            pen=pg.mkPen(UP, width=1, style=Qt.PenStyle.DashLine))
        self.plot.addItem(self.last_line, ignoreBounds=True)
        self.last_tag = pg.TextItem("", anchor=(1, 0.5),
                                    fill=pg.mkBrush(UP), color=BG)
        self.plot.addItem(self.last_tag, ignoreBounds=True)

        # 十字光标
        self.vline = pg.InfiniteLine(angle=90, movable=False,
                                     pen=pg.mkPen("#474d57", style=Qt.PenStyle.DashLine))
        self.hline = pg.InfiniteLine(angle=0, movable=False,
                                     pen=pg.mkPen("#474d57", style=Qt.PenStyle.DashLine))
        self.plot.addItem(self.vline, ignoreBounds=True)
        self.plot.addItem(self.hline, ignoreBounds=True)

        self.price_tag = pg.TextItem("", anchor=(1, 0.5),
                                     fill=pg.mkBrush(LAST_BG), color="#eaecef")
        self.time_tag = pg.TextItem("", anchor=(0.5, 1),
                                    fill=pg.mkBrush(LAST_BG), color="#eaecef")
        self.plot.addItem(self.price_tag, ignoreBounds=True)
        self.plot.addItem(self.time_tag, ignoreBounds=True)

        self.vline.setVisible(False)
        self.hline.setVisible(False)
        self.price_tag.setVisible(False)
        self.time_tag.setVisible(False)
        self.last_tag.setVisible(False)

        self.plot.scene().sigMouseMoved.connect(self._on_mouse_moved)
        self.plot.scene().sigMouseClicked.connect(self._on_mouse_clicked)

        root.addWidget(self.plot, 1)

        self.setStyleSheet(f"""
            QWidget {{ background:{BG}; color:#eaecef; }}
            QToolButton {{ color:{TEXT}; border:1px solid {AXIS}; border-radius:4px;
                          padding:3px 10px; background:transparent; }}
            QToolButton:hover {{ color:#eaecef; border-color:#4b5563; }}
            QToolButton:checked {{ background:{AXIS}; color:#eaecef;
                                   border-color:{AXIS}; }}
            QLabel {{ color:{TEXT}; }}
        """)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    # ---------------- 数据 ----------------
    def set_symbol(self, symbol: str, reload: bool = True):
        if not symbol:
            return
        changed = symbol != self.symbol
        self.symbol = symbol
        if changed:
            self._view_key = None
        if reload:
            self.reload()

    def set_interval(self, interval: str):
        if interval == self.interval:
            return
        self.interval = interval
        self._view_key = None
        self.reload()

    def reload(self):
        if not self.symbol:
            return
        self._seq += 1
        seq = self._seq
        symbol, interval = self.symbol, self.interval
        self.info.setText("加载中…")
        run_async(
            registry.get_candles,
            lambda data: self._on_data(seq, symbol, interval, data),
            lambda err: self._on_error(seq, err),
            symbol, interval, config.K线上限,
        )

    def _on_data(self, seq: int, symbol: str, interval: str, data):
        if seq != self._seq:
            return
        if not data:
            self.info.setText("无数据")
            return

        data = data[-config.K线上限:]
        old_n = len(self.candles)
        self.candles = data
        self.candle_item.set_data(data)

        ts = [c.ts for c in data]
        fmt = "%m-%d %H:%M" if interval in ("1m", "5m", "15m", "1h") else "%y-%m-%d"
        self.xaxis.set_data(ts, fmt)
        self.xaxis.update()

        n = len(data)
        # 不限制左右边界：可自由拖动，也能拖到最后一根之外的空白区（双击复位）
        self.vb.setLimits(xMin=None, xMax=None)

        key = (symbol, interval)
        if self._view_key != key:
            # 换标的/周期：显示最后 N 根
            self._view_key = key
            self.plot.setXRange(max(0, n - config.默认显示K线根数), n + 1, padding=0)
        else:
            # 同一标的刷新：只有原本就停在最右侧时才跟随最新一根
            x0, x1 = self.vb.viewRange()[0]
            if old_n == 0 or (old_n - 1 <= x1 <= old_n + 5):
                width = max(20, min(config.默认显示K线根数, x1 - x0))
                self.plot.setXRange(n - width, n + 1, padding=0)

        last = data[-1].close
        color = UP if data[-1].close >= data[-1].open else DOWN
        self.last_line.setPen(pg.mkPen(color, width=1, style=Qt.PenStyle.DashLine))
        self.last_line.setPos(last)
        self.last_tag.fill = pg.mkBrush(color)
        self.last_tag.setColor(BG)
        self.last_tag.setText(fmt_price(last))
        self.last_tag.setVisible(True)
        self._position_floating_tags()

        self.info.setText(f"{symbol} · {_INTERVAL_LABEL.get(interval, interval)} · "
                          f"{n} 根 · 最新 {fmt_price(last)}")
        self.dataLoaded.emit(symbol, interval, n)

    def _on_error(self, seq: int, err: str):
        if seq != self._seq:
            return
        self.info.setText("加载失败")
        self.errorOccurred.emit(err)

    # ---------------- 视野 / 自动纵轴 ----------------
    def _on_xrange_changed(self, *_):
        if self._updating_y or not self.candles:
            return
        x0, x1 = self.vb.viewRange()[0]
        i0 = max(0, int(math.floor(x0)))
        i1 = min(len(self.candles) - 1, int(math.ceil(x1)))
        if i1 < i0:
            self._position_floating_tags()
            return
        visible = self.candles[i0:i1 + 1]
        lo = min(c.low for c in visible)
        hi = max(c.high for c in visible)
        pad = (hi - lo) * 0.08 or (hi * 0.005 if hi else 1)
        self._updating_y = True
        self.vb.setYRange(lo - pad, hi + pad, padding=0)
        self._updating_y = False
        self._position_floating_tags()

    def _position_floating_tags(self):
        if not self.candles:
            return
        x0, x1 = self.vb.viewRange()[0]
        y0, y1 = self.vb.viewRange()[1]
        last = self.candles[-1].close
        self.last_tag.setPos(x1, last)
        self.price_tag.setPos(x1, self.hline.value())
        self.time_tag.setPos(self.vline.value(), y0)

    # ---------------- 十字光标 ----------------
    def _on_mouse_moved(self, pos):
        if not self.candles:
            return
        if not self.vb.sceneBoundingRect().contains(pos):
            self._hide_crosshair()
            return

        point = self.vb.mapSceneToView(pos)
        i = int(round(point.x()))
        if i < 0 or i >= len(self.candles):
            self._hide_crosshair()
            return

        c = self.candles[i]
        self.vline.setPos(i)
        self.hline.setPos(point.y())
        self.vline.setVisible(True)
        self.hline.setVisible(True)

        prev = self.candles[i - 1].close if i > 0 else c.open
        chg = (c.close - prev) / prev * 100 if prev else 0
        t = datetime.fromtimestamp(c.ts).strftime("%Y-%m-%d %H:%M")
        self.info.setText(
            f"{t}   开 {fmt_price(c.open)}  高 {fmt_price(c.high)}  "
            f"低 {fmt_price(c.low)}  收 {fmt_price(c.close)}  "
            f"涨跌 {chg:+.2f}%"
        )

        self.price_tag.setText(fmt_price(point.y()))
        self.price_tag.setVisible(True)
        self.time_tag.setText(t)
        self.time_tag.setVisible(True)
        self._position_floating_tags()

    def _hide_crosshair(self):
        self.vline.setVisible(False)
        self.hline.setVisible(False)
        self.price_tag.setVisible(False)
        self.time_tag.setVisible(False)
        if self.candles:
            last = self.candles[-1].close
            self.info.setText(
                f"{self.symbol} · {_INTERVAL_LABEL.get(self.interval, self.interval)} · "
                f"{len(self.candles)} 根 · 最新 {fmt_price(last)}")

    def _on_mouse_clicked(self, ev):
        if ev.double() and self.candles:
            n = len(self.candles)
            self.plot.setXRange(max(0, n - config.默认显示K线根数), n + 1, padding=0)
