# -*- coding: utf-8 -*-
"""历史仓位窗口（由右侧二级菜单「📜 历史」打开）"""
import csv
from datetime import datetime

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QBrush
from PyQt6.QtWidgets import (QComboBox, QDialog, QFileDialog,
                             QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                             QPushButton, QTableWidget, QTableWidgetItem,
                             QVBoxLayout)

import config
from core.fmt import fmt_money, fmt_price, fmt_signed_money

COLUMNS = ["平仓时间", "标的", "方向", "数量", "杠杆", "开仓价", "平仓价",
           "保证金", "手续费", "净盈亏", "收益率", "持仓时长", "平仓原因"]
REASONS = ["全部", "手动", "止盈", "止损", "强平", "反手", "重置"]


def _parse_time(s: str) -> datetime | None:
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def _duration(opened: str, closed: str) -> str:
    a, b = _parse_time(opened), _parse_time(closed)
    if not a or not b:
        return "—"
    secs = max(0, int((b - a).total_seconds()))
    if secs < 3600:
        return f"{secs // 60} 分钟"
    if secs < 86400:
        return f"{secs / 3600:.1f} 小时"
    return f"{secs / 86400:.1f} 天"


class HistoryDialog(QDialog):
    def __init__(self, storage, parent=None):
        super().__init__(parent)
        self.storage = storage
        self.setWindowTitle("历史仓位")
        self.setModal(False)
        self.resize(1080, 620)
        self._build_ui()
        self.refresh()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("标的"))
        self.symbol_combo = QComboBox()
        self.symbol_combo.setMinimumWidth(110)
        self.symbol_combo.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.symbol_combo)

        bar.addWidget(QLabel("平仓原因"))
        self.reason_combo = QComboBox()
        self.reason_combo.addItems(REASONS)
        self.reason_combo.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.reason_combo)

        bar.addStretch(1)

        btn_refresh = QPushButton("刷新")
        btn_refresh.clicked.connect(self.refresh)
        bar.addWidget(btn_refresh)

        btn_export = QPushButton("导出 CSV")
        btn_export.clicked.connect(self.export_csv)
        bar.addWidget(btn_export)
        root.addLayout(bar)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(0, 150)
        for col in range(1, len(COLUMNS) - 1):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        self.summary = QLabel("—")
        self.summary.setStyleSheet("color:#8b949e;")
        root.addWidget(self.summary)

        self.setStyleSheet("""
            QDialog { background:#0d1117; color:#c9d1d9; }
            QLabel { color:#8b949e; }
            QComboBox, QPushButton { background:#161b22; color:#c9d1d9;
                                     border:1px solid #30363d; border-radius:4px;
                                     padding:4px 10px; }
            QComboBox:focus, QPushButton:hover { border-color:#58a6ff; }
            QTableWidget { background:#0d1117; border:1px solid #21262d;
                           color:#c9d1d9; font-size:12px; }
            QHeaderView::section { background:#161b22; color:#8b949e;
                                   border:none; padding:5px; }
            QTableWidget::item { border-bottom:1px solid #161b22; }
        """)

    # ---------------- 数据 ----------------
    def _reload_symbols(self):
        rows = self.storage.list_history(limit=20000)
        symbols = sorted({r["symbol"] for r in rows})
        current = self.symbol_combo.currentText()
        self.symbol_combo.blockSignals(True)
        self.symbol_combo.clear()
        self.symbol_combo.addItem("全部")
        self.symbol_combo.addItems(symbols)
        idx = self.symbol_combo.findText(current)
        self.symbol_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.symbol_combo.blockSignals(False)

    def refresh(self, *_):
        self._reload_symbols()
        sym = self.symbol_combo.currentText()
        reason = self.reason_combo.currentText()
        rows = self.storage.list_history(
            symbol=None if sym in ("", "全部") else sym,
            reason=None if reason in ("", "全部") else reason,
        )

        up, down = config.涨跌颜色表.get(config.涨跌配色, config.涨跌颜色表["红涨绿跌"])

        self.table.setRowCount(0)
        total_pnl = 0.0
        wins = 0
        liq_count = 0
        durations = []

        for r in rows:
            pnl = float(r["pnl"])
            total_pnl += pnl
            if pnl > 0:
                wins += 1
            if r["close_reason"] == "强平":
                liq_count += 1
            durations.append(_duration(r["opened_at"], r["closed_at"]))

            row = self.table.rowCount()
            self.table.insertRow(row)
            side = "多" if r["side"] == "long" else "空"
            reason_text = r["close_reason"] + ("（穿仓）" if r["bankrupt"] else "")
            values = [
                r["closed_at"], r["symbol"], side, f"{r['qty']:g}",
                f"{r['leverage']:.1f}x", fmt_price(r['entry_price']),
                fmt_price(r['exit_price']), fmt_money(r['margin']),
                fmt_money(r['fee']), fmt_signed_money(pnl),
                f"{r['pnl_pct']:+.2f}%", _duration(r["opened_at"], r["closed_at"]),
                reason_text,
            ]
            for col, v in enumerate(values):
                item = QTableWidgetItem(str(v))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col in (7, 8, 9, 10):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                          | Qt.AlignmentFlag.AlignVCenter)
                if col == 9:
                    item.setForeground(QBrush(QColor(up if pnl >= 0 else down)))
                if r["close_reason"] == "强平":
                    item.setBackground(QBrush(QColor("#3d1214")))
                    item.setForeground(QBrush(QColor("#ff7b72")))
                self.table.setItem(row, col, item)

        n = len(rows)
        win_rate = (wins / n * 100) if n else 0.0
        self.summary.setText(
            f"共 {n} 笔    累计净盈亏 {fmt_signed_money(total_pnl)}    胜率 {win_rate:.1f}%    "
            f"强平 {liq_count} 次    最近持仓时长 {durations[0] if durations else '—'}"
        )
        self.table.scrollToTop()

    # ---------------- 导出 ----------------
    def export_csv(self):
        if self.table.rowCount() == 0:
            QMessageBox.information(self, "导出", "没有可导出的记录。")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出历史仓位", "历史仓位.csv", "CSV 文件 (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(COLUMNS)
                for row in range(self.table.rowCount()):
                    writer.writerow([
                        self.table.item(row, col).text()
                        if self.table.item(row, col) else ""
                        for col in range(len(COLUMNS))
                    ])
            QMessageBox.information(self, "导出", f"已导出到：\n{path}")
        except OSError as e:
            QMessageBox.warning(self, "导出失败", str(e))
