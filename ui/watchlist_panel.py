# -*- coding: utf-8 -*-
"""左侧自选列表（二级菜单：添加 / 删除 / 排序 / 刷新）"""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (QAbstractItemView, QHeaderView, QInputDialog,
                             QLabel, QMenu, QToolButton, QTreeWidget,
                             QTreeWidgetItem, QVBoxLayout, QHBoxLayout, QWidget)

import config
from core.fmt import fmt_price
from core.models import Quote

COL_SYMBOL, COL_PRICE, COL_CHG = range(3)


class WatchlistPanel(QWidget):
    symbolSelected = pyqtSignal(str)
    refreshRequested = pyqtSignal()

    def __init__(self, storage, parent=None):
        super().__init__(parent)
        self.storage = storage
        self._symbols: list[str] = []
        self._build_ui()
        self.reload()

    # ---------------- UI ----------------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        head = QHBoxLayout()
        title = QLabel("自选")
        title.setStyleSheet("font-weight:600; color:#c9d1d9; font-size:14px;")
        head.addWidget(title)
        head.addStretch(1)

        self.btn_add = QToolButton()
        self.btn_add.setText("＋")
        self.btn_add.setToolTip("添加自选")
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add.clicked.connect(self._add_symbol)
        head.addWidget(self.btn_add)

        self.btn_refresh = QToolButton()
        self.btn_refresh.setText("⟳")
        self.btn_refresh.setToolTip("立即刷新（绕过缓存）")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(self.refreshRequested.emit)
        head.addWidget(self.btn_refresh)

        self.btn_menu = QToolButton()
        self.btn_menu.setText("☰")
        self.btn_menu.setToolTip("编辑自选")
        self.btn_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_menu.setMenu(self._make_menu())
        head.addWidget(self.btn_menu)

        root.addLayout(head)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        head_view = self.tree.header()
        head_view.setSectionResizeMode(COL_SYMBOL, QHeaderView.ResizeMode.Fixed)
        head_view.setSectionResizeMode(COL_PRICE, QHeaderView.ResizeMode.Stretch)
        head_view.setSectionResizeMode(COL_CHG, QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(COL_SYMBOL, config.自选列宽[0])
        self.tree.setColumnWidth(COL_CHG, config.自选列宽[2])
        self.tree.currentItemChanged.connect(self._on_current_changed)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        root.addWidget(self.tree, 1)

        self.setStyleSheet("""
            QWidget { background:#0d1117; color:#c9d1d9; }
            QToolButton { background:transparent; border:none; color:#8b949e;
                          font-size:15px; padding:2px 4px; }
            QToolButton:hover { color:#58a6ff; }
            QTreeWidget { background:#0d1117; border:1px solid #21262d;
                          outline:none; }
            QTreeWidget::item { height:46px; border-bottom:1px solid #161b22; }
            QTreeWidget::item:selected { background:#161b22; }
            QMenu { background:#161b22; color:#c9d1d9; border:1px solid #30363d; }
            QMenu::item { padding:6px 22px; }
            QMenu::item:selected { background:#1f6feb; }
        """)
        self.setMinimumWidth(240)
        self.setMaximumWidth(340)

    def _make_menu(self) -> QMenu:
        m = QMenu(self)
        m.addAction("添加代码…", self._add_symbol)
        m.addSeparator()
        m.addAction("删除当前", self.remove_current)
        m.addAction("上移", lambda: self._move(-1))
        m.addAction("下移", lambda: self._move(1))
        m.addSeparator()
        m.addAction("立即刷新", self.refreshRequested.emit)
        return m

    # ---------------- 数据 ----------------
    def reload(self):
        symbols = self.storage.get_watchlist()
        if not symbols:
            symbols = list(config.默认自选)
            self.storage.set_watchlist(symbols)
        self.set_symbols(symbols)

    def set_symbols(self, symbols: list[str]):
        current = self.current_symbol()
        self._symbols = list(symbols)
        self.tree.blockSignals(True)
        self.tree.clear()
        for s in symbols:
            item = QTreeWidgetItem([s, "—", "—"])
            item.setData(COL_SYMBOL, Qt.ItemDataRole.UserRole, s)
            item.setTextAlignment(COL_PRICE, Qt.AlignmentFlag.AlignRight
                                  | Qt.AlignmentFlag.AlignVCenter)
            item.setTextAlignment(COL_CHG, Qt.AlignmentFlag.AlignCenter)
            self.tree.addTopLevelItem(item)
        self.tree.blockSignals(False)

        target = current if current in symbols else (symbols[0] if symbols else None)
        if target:
            self.select_symbol(target, emit=True)

    def current_symbol(self) -> str | None:
        item = self.tree.currentItem()
        if not item:
            return None
        return item.data(COL_SYMBOL, Qt.ItemDataRole.UserRole)

    def select_symbol(self, symbol: str, emit: bool = False):
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item.data(COL_SYMBOL, Qt.ItemDataRole.UserRole) == symbol:
                self.tree.setCurrentItem(item)
                if emit:
                    self.symbolSelected.emit(symbol)
                break

    def update_quotes(self, quotes: dict[str, Quote]):
        up_color, down_color = config.涨跌颜色表.get(config.涨跌配色,
                                                    config.涨跌颜色表["红涨绿跌"])
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            s = item.data(COL_SYMBOL, Qt.ItemDataRole.UserRole)
            q = quotes.get(s)
            if not q:
                continue
            if not q.ok:
                item.setText(COL_PRICE, "—")
                item.setText(COL_CHG, "离线")
                item.setForeground(COL_CHG, QBrush(QColor("#8b949e")))
                continue

            color = QColor(up_color if q.change_pct >= 0 else down_color)
            item.setText(COL_PRICE, fmt_price(q.last))
            item.setText(COL_CHG, f"{q.change_pct:+.2f}%")
            item.setForeground(COL_PRICE, QBrush(color))
            item.setForeground(COL_CHG, QBrush(color))

            if q.extended and q.session:
                item.setToolTip(COL_PRICE, f"{q.session}价")
            else:
                item.setToolTip(COL_PRICE, "")

            # 跌幅超阈值：代码后加感叹号，并给出悬停提示
            name = item.text(COL_SYMBOL).replace(" ⚠", "")
            if q.change_pct <= -abs(config.跌幅提醒阈值):
                item.setText(COL_SYMBOL, name + " ⚠")
                item.setToolTip(COL_CHG, f"日内跌幅已超过提醒阈值 "
                                         f"(-{abs(config.跌幅提醒阈值):.1f}%)")
            else:
                item.setText(COL_SYMBOL, name)
                item.setToolTip(COL_CHG, "")

    # ---------------- 操作 ----------------
    def _add_symbol(self):
        text, ok = QInputDialog.getText(self, "添加自选", "输入代码（如 AAPL / BTC-USD）：")
        if not ok or not text.strip():
            return
        symbol = text.strip().upper()
        if self.storage.add_symbol(symbol):
            self.reload()
            self.select_symbol(symbol, emit=True)
            self.refreshRequested.emit()
        else:
            self.tree.setFocus()

    def remove_current(self):
        s = self.current_symbol()
        if not s:
            return
        self.storage.remove_symbol(s)
        self.reload()

    def _move(self, delta: int):
        s = self.current_symbol()
        if not s:
            return
        self.storage.move_symbol(s, delta)
        self.reload()
        self.select_symbol(s, emit=True)

    def _on_current_changed(self, cur, _prev):
        if cur:
            self.symbolSelected.emit(cur.data(COL_SYMBOL, Qt.ItemDataRole.UserRole))

    def _show_context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item:
            self.tree.setCurrentItem(item)
        menu = self._make_menu()
        menu.exec(self.tree.viewport().mapToGlobal(pos))
