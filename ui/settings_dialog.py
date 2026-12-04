# -*- coding: utf-8 -*-
"""账户设置 / 重置（右侧二级菜单 ⚙ 打开）"""
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QDialog, QDoubleSpinBox, QFormLayout,
                             QHBoxLayout, QLabel, QMessageBox, QPushButton,
                             QVBoxLayout, QWidget)

import config
from core import autostart


class SettingsDialog(QDialog):
    resetRequested = pyqtSignal(float)
    historyCleared = pyqtSignal()

    def __init__(self, storage, trader, prices: dict[str, float] | None = None,
                 parent=None):
        super().__init__(parent)
        self.storage = storage
        self.trader = trader
        self.prices = prices or {}
        self.setWindowTitle("账户设置")
        self.setModal(True)
        self.setMinimumWidth(380)
        self._build_ui()
        self._load()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.initial_spin = QDoubleSpinBox()
        self.initial_spin.setRange(1.0, 1e12)
        self.initial_spin.setDecimals(2)
        self.initial_spin.setSingleStep(1000)
        self.initial_spin.setPrefix("$ ")
        self.initial_spin.setGroupSeparatorShown(True)
        form.addRow("初始资金（USD）", self.initial_spin)

        self.info_label = QLabel("—")
        self.info_label.setStyleSheet("color:#8b949e; font-size:12px;")
        form.addRow("", self.info_label)
        root.addLayout(form)

        row = QHBoxLayout()
        btn_save = QPushButton("保存初始资金")
        btn_save.clicked.connect(self.save_initial)
        row.addWidget(btn_save)

        btn_reset = QPushButton("重置账户")
        btn_reset.setStyleSheet("QPushButton { color:#ff7b72; border-color:#5a1d1f; }")
        btn_reset.clicked.connect(self.reset_account)
        row.addWidget(btn_reset)
        root.addLayout(row)

        line = QWidget()
        line.setFixedHeight(1)
        line.setStyleSheet("background:#21262d;")
        root.addWidget(line)

        self.chk_startup = QCheckBox("开机自动启动（写入 HKCU，无需管理员）")
        self.chk_startup.setChecked(autostart.is_enabled())
        self.chk_startup.toggled.connect(self._toggle_startup)
        root.addWidget(self.chk_startup)

        self.chk_reverse = QCheckBox("反向单自动反手（先平后开）")
        self.chk_reverse.setChecked(config.允许自动反手)
        self.chk_reverse.toggled.connect(self._toggle_reverse)
        root.addWidget(self.chk_reverse)

        line2 = QWidget()
        line2.setFixedHeight(1)
        line2.setStyleSheet("background:#21262d;")
        root.addWidget(line2)

        btn_clear = QPushButton("清空历史仓位…")
        btn_clear.clicked.connect(self.clear_history)
        root.addWidget(btn_clear)

        hint = QLabel("说明：初始资金只作为重置基准，不会改变当前现金。\n"
                      "重置会平掉全部仓位，并清空历史仓位记录。")
        hint.setStyleSheet("color:#8b949e; font-size:12px;")
        hint.setWordWrap(True)
        root.addWidget(hint)

        root.addStretch(1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        root.addLayout(btns)

        self.setStyleSheet("""
            QDialog { background:#0d1117; color:#c9d1d9; }
            QLabel { color:#c9d1d9; }
            QDoubleSpinBox { background:#161b22; border:1px solid #30363d;
                             border-radius:4px; padding:5px 8px; color:#c9d1d9; }
            QPushButton { background:#161b22; color:#c9d1d9;
                          border:1px solid #30363d; border-radius:4px;
                          padding:6px 12px; }
            QPushButton:hover { border-color:#58a6ff; }
            QCheckBox { color:#c9d1d9; }
        """)

    def _load(self):
        acc = self.storage.get_account()
        self.initial_spin.setValue(float(acc.get("initial_balance", config.初始资金)))
        s = self.trader.summary(self.prices)
        self.info_label.setText(
            f"当前现金 ${s['cash']:,.2f} · 持仓保证金 ${s['margin']:,.2f} · "
            f"总资产 ${s['equity']:,.2f}"
        )

    # ---------------- 操作 ----------------
    def save_initial(self):
        acc = self.storage.get_account()
        self.storage.set_account(float(acc.get("cash", 0.0)),
                                 initial_balance=self.initial_spin.value())
        QMessageBox.information(self, "已保存",
                                f"初始资金已设为 ${self.initial_spin.value():,.2f}\n"
                                "下次重置账户时会使用该金额。")
        self._load()

    def reset_account(self):
        positions = self.trader.positions()
        n = len(positions)
        amount = self.initial_spin.value()
        text = (f"将平仓所有当前持仓（共 {n} 个），并把账户恢复为初始资金 "
                f"${amount:,.2f}。\n\n此操作不可撤销，是否确定？")
        reply = QMessageBox.question(
            self, "重置账户", text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.resetRequested.emit(amount)
        self.accept()

    def clear_history(self):
        reply = QMessageBox.question(
            self, "清空历史仓位",
            "将删除全部历史仓位记录（不影响当前持仓与资金）。是否确定？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.storage.clear_history()
        self.historyCleared.emit()
        QMessageBox.information(self, "已清空", "历史仓位记录已清空。")

    def _toggle_startup(self, checked: bool):
        if not autostart.set_enabled(checked):
            self.chk_startup.blockSignals(True)
            self.chk_startup.setChecked(not checked)
            self.chk_startup.blockSignals(False)
            QMessageBox.warning(self, "设置失败", "无法写入开机启动项。")

    def _toggle_reverse(self, checked: bool):
        config.允许自动反手 = checked
