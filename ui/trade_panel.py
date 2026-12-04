# -*- coding: utf-8 -*-
"""右侧交易面板：报价 / 下单 / 持仓 / 账户"""
import math
from datetime import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QComboBox, QFrame, QGridLayout, QHBoxLayout,
                             QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy,
                             QSlider, QTableWidget, QTableWidgetItem, QToolButton,
                             QVBoxLayout, QWidget, QHeaderView)

import config
from core import risk
from core.datasource.base import is_crypto
from core.fmt import fmt_money, fmt_price, fmt_signed_money
from core.models import Position, Quote


class TradePanel(QWidget):
    historyRequested = pyqtSignal()
    settingsRequested = pyqtSignal()
    tradeRequested = pyqtSignal(dict)          # {symbol, side, qty, leverage, tp, sl}
    closeRequested = pyqtSignal(str)           # 手动平仓
    editTpSlRequested = pyqtSignal(str)        # 修改止盈止损
    alertSettingsRequested = pyqtSignal()      # 跌幅提醒设置
    alertsPauseToggled = pyqtSignal(bool)      # 暂停/恢复提醒

    def __init__(self, trader, parent=None):
        super().__init__(parent)
        self.trader = trader
        self.symbol = ""
        self.side = "long"
        self.mode = "qty"            # qty = 按数量 / amount = 按金额
        self.last_price = 0.0
        self._prices: dict[str, float] = {}
        self._syncing = False
        self._build_ui()
        self.set_side("long")
        self.refresh_account()
        self.refresh_positions({})

    # ---------------- UI ----------------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        # 标题栏
        head = QHBoxLayout()
        t = QLabel("交易")
        t.setStyleSheet("font-weight:600; font-size:14px;")
        head.addWidget(t)
        head.addStretch(1)
        self.btn_history = QToolButton()
        self.btn_history.setText("📜 历史")
        self.btn_history.setToolTip("历史仓位")
        self.btn_history.clicked.connect(self.historyRequested.emit)
        head.addWidget(self.btn_history)
        self.btn_settings = QToolButton()
        self.btn_settings.setText("⚙")
        self.btn_settings.setToolTip("账户设置 / 重置")
        self.btn_settings.clicked.connect(self.settingsRequested.emit)
        head.addWidget(self.btn_settings)

        self.btn_more = QToolButton()
        self.btn_more.setText("⋯")
        self.btn_more.setToolTip("更多功能")
        self.btn_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_more.setMenu(self._make_more_menu())
        head.addWidget(self.btn_more)
        root.addLayout(head)

        # 报价
        self.sym_label = QLabel("—")
        self.sym_label.setStyleSheet("font-size:15px; color:#c9d1d9;")
        root.addWidget(self.sym_label)

        price_row = QHBoxLayout()
        self.price_label = QLabel("—")
        self.price_label.setStyleSheet("font-size:26px; font-weight:600;")
        self.pct_label = QLabel("")
        self.pct_label.setStyleSheet("font-size:14px;")
        price_row.addWidget(self.price_label)
        price_row.addWidget(self.pct_label)
        price_row.addStretch(1)
        root.addLayout(price_row)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color:#21262d;")
        root.addWidget(line)

        # 方向
        dir_row = QHBoxLayout()
        dir_row.addWidget(QLabel("方向"))
        self.btn_long = QPushButton("做多")
        self.btn_short = QPushButton("做空")
        self.btn_long.setObjectName("btn_long")
        self.btn_short.setObjectName("btn_short")
        for b in (self.btn_long, self.btn_short):
            b.setCheckable(True)
            b.setFixedHeight(30)
        self.btn_long.setChecked(True)
        self.btn_long.clicked.connect(lambda: self.set_side("long"))
        self.btn_short.clicked.connect(lambda: self.set_side("short"))
        dir_row.addWidget(self.btn_long)
        dir_row.addWidget(self.btn_short)
        root.addLayout(dir_row)

        # 下单方式：按数量 / 按金额
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("下单"))
        self.btn_qty = QPushButton("按数量")
        self.btn_amount = QPushButton("按金额")
        for b in (self.btn_qty, self.btn_amount):
            b.setCheckable(True)
            b.setFixedHeight(26)
        self.btn_qty.setChecked(True)
        self.btn_qty.clicked.connect(lambda: self.set_mode("qty"))
        self.btn_amount.clicked.connect(lambda: self.set_mode("amount"))
        mode_row.addWidget(self.btn_qty)
        mode_row.addWidget(self.btn_amount)
        root.addLayout(mode_row)

        # 表单
        form = QGridLayout()
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(6)

        self.unit_label = QLabel("数量")
        form.addWidget(self.unit_label, 0, 0)
        self.qty_edit = QLineEdit()
        self.qty_edit.setPlaceholderText("股 / 枚")
        form.addWidget(self.qty_edit, 0, 1, 1, 3)
        self.amount_edit = QLineEdit()
        self.amount_edit.setPlaceholderText("交易金额 USD")
        self.amount_edit.setVisible(False)
        form.addWidget(self.amount_edit, 0, 1, 1, 3)

        form.addWidget(QLabel("杠杆"), 1, 0)
        self.lev_combo = QComboBox()
        for lev in config.杠杆可选:
            self.lev_combo.addItem(f"{lev}x", lev)
        idx = self.lev_combo.findData(config.默认杠杆)
        if idx >= 0:
            self.lev_combo.setCurrentIndex(idx)
        form.addWidget(self.lev_combo, 1, 1, 1, 3)

        form.addWidget(QLabel("止盈"), 2, 0)
        self.tp_edit = QLineEdit()
        self.tp_edit.setPlaceholderText("% 或价格，留空不设")
        form.addWidget(self.tp_edit, 2, 1, 1, 3)

        form.addWidget(QLabel("止损"), 3, 0)
        self.sl_edit = QLineEdit()
        self.sl_edit.setPlaceholderText("% 或价格，留空不设")
        form.addWidget(self.sl_edit, 3, 1, 1, 3)

        root.addLayout(form)

        # 仓位滑块（0~100% 可用保证金）
        slider_row = QHBoxLayout()
        slider_row.addWidget(QLabel("仓位"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(0)
        self.slider.setToolTip("按可用保证金比例快速填写")
        self.slider_label = QLabel("0%")
        self.slider_label.setFixedWidth(38)
        self.slider_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        slider_row.addWidget(self.slider, 1)
        slider_row.addWidget(self.slider_label)
        root.addLayout(slider_row)

        self.estimate = QLabel("保证金 —    手续费 —")
        self.estimate.setStyleSheet("color:#8b949e; font-size:12px;")
        root.addWidget(self.estimate)

        self.btn_trade = QPushButton("买入 / 做多")
        self.btn_trade.setFixedHeight(38)
        self.btn_trade.setStyleSheet("""
            QPushButton { background:#1f6feb; color:#fff; border:none;
                          border-radius:4px; font-size:15px; font-weight:600; }
            QPushButton:hover { background:#388bfd; }
            QPushButton:pressed { background:#1a5fd0; }
        """)
        self.btn_trade.clicked.connect(self._submit)
        root.addWidget(self.btn_trade)

        self.qty_edit.textChanged.connect(self._update_estimate)
        self.amount_edit.textChanged.connect(self._update_estimate)
        self.lev_combo.currentIndexChanged.connect(self._update_estimate)
        self.slider.valueChanged.connect(self._on_slider)

        # 当前持仓
        pos_head = QLabel("当前持仓")
        pos_head.setStyleSheet("color:#8b949e; margin-top:4px;")
        root.addWidget(pos_head)

        self.pos_table = QTableWidget(0, 5)
        self.pos_table.setHorizontalHeaderLabels(["方向", "数量", "均价", "强平", "盈亏"])
        self.pos_table.verticalHeader().setVisible(False)
        self.pos_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.pos_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.pos_table.setShowGrid(False)
        self.pos_table.setFixedHeight(118)
        self.pos_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.pos_table.customContextMenuRequested.connect(self._show_pos_menu)
        hh = self.pos_table.horizontalHeader()
        for col, w in enumerate((34, 50, 68, 66)):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.pos_table.setColumnWidth(col, w)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.pos_table)

        # 账户
        acc_head = QLabel("账户（模拟盘 · USD）")
        acc_head.setStyleSheet("color:#8b949e; margin-top:4px;")
        root.addWidget(acc_head)

        self.acc_labels: dict[str, QLabel] = {}
        acc = QGridLayout()
        acc.setHorizontalSpacing(6)
        acc.setVerticalSpacing(3)
        for i, (key, name) in enumerate([("cash", "可用现金"), ("margin", "占用保证金"),
                                         ("equity", "总资产"), ("pnl", "已实现盈亏")]):
            lb = QLabel(name)
            lb.setStyleSheet("color:#8b949e; font-size:12px;")
            val = QLabel("—")
            val.setAlignment(Qt.AlignmentFlag.AlignRight)
            acc.addWidget(lb, i // 2, (i % 2) * 2)
            acc.addWidget(val, i // 2, (i % 2) * 2 + 1)
            self.acc_labels[key] = val
        root.addLayout(acc)

        root.addStretch(1)
        self.setMinimumWidth(290)
        self.setMaximumWidth(380)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)

        self.setStyleSheet("""
            QWidget { background:#0d1117; color:#c9d1d9; }
            QLabel { color:#c9d1d9; }
            QLineEdit, QComboBox { background:#161b22; border:1px solid #30363d;
                                   border-radius:4px; padding:5px 7px; color:#c9d1d9; }
            QLineEdit:focus, QComboBox:focus { border-color:#58a6ff; }
            QToolButton { background:transparent; border:none; color:#8b949e;
                          padding:2px 5px; }
            QToolButton:hover { color:#58a6ff; }
            QPushButton { background:#161b22; color:#8b949e;
                          border:1px solid #30363d; border-radius:4px; }
            QPushButton:checked { background:#238636; color:#fff;
                                  border-color:#238636; }
            QPushButton#btn_long:checked { background:#0ecb81; border-color:#0ecb81;
                                           color:#0b0e11; }
            QPushButton#btn_short:checked { background:#f6465d; border-color:#f6465d;
                                            color:#fff; }
            QSlider::groove:horizontal { height:4px; background:#2b3139;
                                        border-radius:2px; }
            QSlider::sub-page:horizontal { background:#0ecb81; border-radius:2px; }
            QSlider::handle:horizontal { width:12px; height:12px; margin:-5px 0;
                                        border-radius:6px; background:#eaecef; }
            QTableWidget { background:#0d1117; border:1px solid #21262d;
                           color:#c9d1d9; font-size:12px; }
            QHeaderView::section { background:#161b22; color:#8b949e;
                                   border:none; padding:3px; font-size:11px; }
        """)

    # ---------------- 更多菜单 ----------------
    def _make_more_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction("跌幅提醒设置…", self.alertSettingsRequested.emit)

        self.act_pause = menu.addAction("暂停提醒")
        self.act_pause.setCheckable(True)
        self.act_pause.toggled.connect(self.alertsPauseToggled.emit)
        return menu

    # ---------------- 外部更新 ----------------
    def set_symbol(self, symbol: str):
        self.symbol = symbol
        self.sym_label.setText(symbol)
        self.qty_edit.setPlaceholderText("枚" if is_crypto(symbol) else "股")

    def set_quote(self, q: Quote):
        if not q or q.symbol != self.symbol:
            return
        self.last_price = q.last
        color = "#0ecb81" if q.change_pct >= 0 else "#f6465d"
        self.price_label.setText(f"${fmt_price(q.last)}" if q.ok else "离线")
        self.price_label.setStyleSheet(f"font-size:26px; font-weight:600; color:{color};")
        pct_text = f"{q.change_pct:+.2f}%" if q.ok else ""
        if q.session and q.extended:
            pct_text += f"  {q.session}"
        self.pct_label.setText(pct_text)
        self.pct_label.setStyleSheet(f"font-size:14px; color:{color};")
        if q.ts:
            self.price_label.setToolTip(
                f"行情时间 {datetime.fromtimestamp(q.ts):%Y-%m-%d %H:%M:%S}")
        self._update_estimate()

    def set_side(self, side: str):
        self.side = side
        self.btn_long.setChecked(side == "long")
        self.btn_short.setChecked(side == "short")
        self.btn_trade.setText("买入 / 做多" if side == "long" else "卖出 / 做空")
        if side == "long":
            bg, fg = "#0ecb81", "#0b0e11"
        else:
            bg, fg = "#f6465d", "#ffffff"
        self.btn_trade.setStyleSheet(f"""
            QPushButton {{ background:{bg}; color:{fg}; border:none;
                          border-radius:4px; font-size:15px; font-weight:600; }}
            QPushButton:hover {{ background:{bg}; }}
            QPushButton:pressed {{ background:{bg}; }}
        """)

    def refresh_account(self, prices: dict[str, float] | None = None):
        if prices is not None:
            self._prices = prices
        s = self.trader.summary(self._prices)
        self.acc_labels["cash"].setText(fmt_money(s['cash']))
        self.acc_labels["margin"].setText(fmt_money(s['margin']))
        self.acc_labels["equity"].setText(fmt_money(s['equity']))
        pnl = s["realized"]
        self.acc_labels["pnl"].setText(fmt_signed_money(pnl))
        color = "#0ecb81" if pnl >= 0 else "#f6465d"
        self.acc_labels["pnl"].setStyleSheet(f"color:{color};")

    def refresh_positions(self, positions: dict[str, Position],
                          prices: dict[str, float] | None = None):
        if prices is not None:
            self._prices = prices
        prices = self._prices
        up, down = config.涨跌颜色表.get(config.涨跌配色, config.涨跌颜色表["红涨绿跌"])

        self.pos_table.setRowCount(0)
        for p in positions.values():
            last = float(prices.get(p.symbol, 0) or 0)
            liq = risk.liq_price(p.side, p.avg_price, p.leverage)
            if last > 0:
                pnl = p.qty * (last - p.avg_price) * (1 if p.is_long else -1)
                dist = risk.distance_to_liq(p.side, p.avg_price, p.leverage, last)
            else:
                pnl = 0.0
                dist = 0.0

            row = self.pos_table.rowCount()
            self.pos_table.insertRow(row)
            vals = ["多" if p.is_long else "空", f"{p.qty:g}",
                    fmt_price(p.avg_price), fmt_price(liq), f"{pnl:+,.2f}"]
            for col, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 4:
                    item.setForeground(QColor(up if pnl >= 0 else down))
                self.pos_table.setItem(row, col, item)
            self.pos_table.item(row, 0).setData(Qt.ItemDataRole.UserRole, p.symbol)

            tip = (f"{p.symbol} {'多' if p.is_long else '空'} {p.qty:g}\n"
                   f"均开价 ${fmt_price(p.avg_price)}  杠杆 {p.leverage:.1f}x\n"
                   f"强平价 ${fmt_price(liq)}  距强平 {dist:.2f}%\n"
                   f"保证金 {fmt_money(p.margin)}")
            if p.tp:
                tip += f"\n止盈 ${fmt_price(p.tp)}"
            if p.sl:
                tip += f"\n止损 ${fmt_price(p.sl)}"
            tip += "\n右键可平仓"
            self.pos_table.setToolTip(tip)

    # ---------------- 内部 ----------------
    def set_mode(self, mode: str):
        """切换：按数量 / 按金额（USD 名义价值）"""
        if mode == self.mode:
            return
        if self.last_price > 0:
            try:
                if mode == "amount":            # 数量 -> 金额
                    qty = self._read_qty()
                    if qty > 0:
                        self.amount_edit.setText(f"${qty * self.last_price:,.2f}")
                else:                            # 金额 -> 数量
                    amount = self._read_amount()
                    if amount > 0:
                        qty = amount / self.last_price
                        if not is_crypto(self.symbol):
                            qty = math.floor(qty)
                        self.qty_edit.setText(f"{qty:g}")
            except ValueError:
                pass

        self.mode = mode
        self.btn_qty.setChecked(mode == "qty")
        self.btn_amount.setChecked(mode == "amount")
        self.unit_label.setText("数量" if mode == "qty" else "金额")
        self.qty_edit.setVisible(mode == "qty")
        self.amount_edit.setVisible(mode == "amount")
        self._update_estimate()

    def _read_qty(self) -> float:
        try:
            return float(self.qty_edit.text().replace(",", "") or 0)
        except ValueError:
            return 0.0

    def _read_amount(self) -> float:
        try:
            return float(self.amount_edit.text().replace(",", "").replace("$", "") or 0)
        except ValueError:
            return 0.0

    def _input_qty(self) -> float:
        """按当前模式换算成下单数量"""
        if self.mode == "amount":
            if self.last_price <= 0:
                return 0.0
            qty = self._read_amount() / self.last_price
            if not is_crypto(self.symbol):
                qty = math.floor(qty)
            return qty
        return self._read_qty()

    def _max_notional(self) -> float:
        cash = self.trader.summary(self._prices)["cash"]
        lev = float(self.lev_combo.currentData() or 1)
        return max(0.0, cash * lev / (1 + config.手续费率))

    def _on_slider(self, value: int):
        self.slider_label.setText(f"{value}%")
        if self.last_price <= 0 or value <= 0:
            return
        notional = self._max_notional() * value / 100.0
        self._syncing = True
        if self.mode == "amount":
            self.amount_edit.setText(f"${notional:,.2f}")
        else:
            qty = notional / self.last_price
            if not is_crypto(self.symbol):
                qty = math.floor(qty)
            self.qty_edit.setText(f"{qty:g}")
        self._syncing = False
        self._update_estimate()

    def _show_pos_menu(self, pos):
        row = self.pos_table.rowAt(pos.y())
        if row < 0:
            return
        item = self.pos_table.item(row, 0)
        if not item:
            return
        symbol = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        act_edit = menu.addAction(f"修改止盈止损 {symbol}…")
        act_edit.triggered.connect(lambda: self.editTpSlRequested.emit(symbol))
        menu.addSeparator()
        act_close = menu.addAction(f"平仓 {symbol}")
        act_close.triggered.connect(lambda: self.closeRequested.emit(symbol))
        menu.exec(self.pos_table.viewport().mapToGlobal(pos))

    def _update_estimate(self):
        qty = self._input_qty()
        lev = self.lev_combo.currentData() or config.默认杠杆
        if qty > 0 and self.last_price > 0:
            notional = qty * self.last_price
            margin = notional / lev
            fee = notional * config.手续费率
            self.estimate.setText(f"保证金 {fmt_money(margin)}    "
                                  f"手续费 {fmt_money(fee)}    "
                                  f"名义 {fmt_money(notional)}")
        else:
            self.estimate.setText("保证金 —    手续费 —")

    def _submit(self):
        qty = self._input_qty()
        if qty <= 0:
            return
        self.tradeRequested.emit({
            "symbol": self.symbol,
            "side": self.side,
            "qty": qty,
            "leverage": self.lev_combo.currentData(),
            "tp": self.tp_edit.text().strip(),
            "sl": self.sl_edit.text().strip(),
        })
