# -*- coding: utf-8 -*-
"""主窗口：左自选 / 中 K 线 / 右交易"""
import logging
import time
from datetime import datetime

from PyQt6.QtCore import Qt, QSettings, QTimer
from PyQt6.QtWidgets import (QInputDialog, QLabel, QMainWindow, QMessageBox,
                             QSplitter, QStatusBar, QWidget, QHBoxLayout)

import config
from core.account import Trader
from core.datasource.registry import registry
from core.fmt import fmt_money, fmt_price, fmt_signed_money
from core.workers import run_async
from ui.chart_widget import ChartWidget
from ui.history_dialog import HistoryDialog
from ui.settings_dialog import SettingsDialog
from ui.trade_panel import TradePanel
from ui.watchlist_panel import WatchlistPanel

log = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, storage, parent=None):
        super().__init__(parent)
        self.storage = storage
        self.trader = Trader(storage)
        self.tray = None
        self._quitting = False
        self._close_hint_shown = config.取消关闭提示
        self._refreshing = False
        self._pending_refresh = False
        self._alerts_paused = False
        self._alert_cooldown: dict[str, float] = {}
        self._liq_warn_cooldown: dict[str, float] = {}
        self._prices: dict[str, float] = {}
        self._current_symbol = ""
        self._history_dialog: HistoryDialog | None = None
        self._sizes_applied = False
        self._saved_sizes: list[int] | None = None

        self.setWindowTitle(config.程序名称)
        self.resize(config.窗口宽度, config.窗口高度)
        self.setMinimumSize(config.最小窗口宽度, config.最小窗口高度)

        self._build_ui()
        self._init_timer()
        self.settings = QSettings(str(config.数据目录 / "ui.ini"),
                                  QSettings.Format.IniFormat)
        self._restore_ui_state()

    # ---------------- UI ----------------
    def _build_ui(self):
        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.watchlist = WatchlistPanel(self.storage)
        self.chart = ChartWidget()
        self.trade = TradePanel(self.trader)

        self.splitter.addWidget(self.watchlist)
        self.splitter.addWidget(self.chart)
        self.splitter.addWidget(self.trade)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([250, 860, 330])
        self.splitter.setHandleWidth(1)

        layout.addWidget(self.splitter)
        self.setCentralWidget(central)

        # 状态栏
        sb = QStatusBar()
        self.status_left = QLabel("模拟盘 · USD")
        self.status_left.setStyleSheet("color:#8b949e; padding-left:6px;")
        self.status_right = QLabel("—")
        self.status_right.setStyleSheet("color:#8b949e; padding-right:6px;")
        sb.addWidget(self.status_left)
        sb.addPermanentWidget(self.status_right)
        sb.setSizeGripEnabled(False)
        self.setStatusBar(sb)

        # 信号
        self.watchlist.symbolSelected.connect(self.on_symbol_selected)
        self.watchlist.refreshRequested.connect(self.refresh_all)
        self.chart.dataLoaded.connect(self._on_chart_loaded)
        self.chart.errorOccurred.connect(self._on_chart_error)
        self.trade.tradeRequested.connect(self.on_trade_requested)
        self.trade.closeRequested.connect(self.on_close_position)
        self.trade.editTpSlRequested.connect(self.on_edit_tpsl)
        self.trade.alertSettingsRequested.connect(self.open_alert_settings)
        self.trade.alertsPauseToggled.connect(self.set_alerts_paused)
        self.trade.historyRequested.connect(self.open_history)
        self.trade.settingsRequested.connect(self.open_settings)

        self.setStyleSheet("""
            QMainWindow, QWidget { background:#0d1117; color:#c9d1d9; }
            QSplitter::handle { background:#21262d; }
            QStatusBar { background:#0d1117; border-top:1px solid #21262d; }
        """)

        # 初始选中第一个自选
        sym = self.watchlist.current_symbol()
        if sym:
            self.on_symbol_selected(sym)

    def _init_timer(self):
        self.quote_timer = QTimer(self)
        self.quote_timer.setInterval(int(config.刷新间隔_可见 * 1000))
        self.quote_timer.timeout.connect(self.refresh_quotes)
        self.quote_timer.start()

        self.chart_timer = QTimer(self)
        self.chart_timer.setInterval(60_000)
        self.chart_timer.timeout.connect(self._auto_reload_chart)
        self.chart_timer.start()

    def set_tray(self, tray):
        self.tray = tray

    # ---------------- 选股 ----------------
    def on_symbol_selected(self, symbol: str):
        self._current_symbol = symbol
        self.chart.set_symbol(symbol)
        self.trade.set_symbol(symbol)
        self.trade.refresh_account(self._prices)
        self.trade.refresh_positions(self.trader.positions(), self._prices)
        self.status_left.setText(f"模拟盘 · USD · {symbol} · 数据源 "
                                 f"{registry.source_name(symbol)}")
        self.refresh_quotes()

    # ---------------- 行情刷新 ----------------
    def refresh_all(self):
        """手动刷新：清缓存 + 拉最新报价 + 重载 K 线"""
        registry.invalidate()
        self.status_right.setText("正在刷新…")
        self.refresh_quotes()
        self.chart.reload()

    def refresh_quotes(self):
        if self._refreshing:
            self._pending_refresh = True
            return
        symbols = self.storage.get_watchlist()
        if self._current_symbol and self._current_symbol not in symbols:
            symbols = symbols + [self._current_symbol]
        if not symbols:
            return

        self._refreshing = True
        run_async(registry.get_quotes, self._on_quotes, self._on_quotes_error, symbols)

    def _on_quotes(self, quotes: dict):
        self._refreshing = False
        self.watchlist.update_quotes(quotes)
        q = quotes.get(self._current_symbol)
        if q:
            self.trade.set_quote(q)

        for s, quote in quotes.items():
            if quote.ok and quote.last > 0:
                self._prices[s] = quote.last

        self._run_risk_checks()
        self.trade.refresh_account(self._prices)
        self.trade.refresh_positions(self.trader.positions(), self._prices)

        now = datetime.now().strftime("%H:%M:%S")
        q_now = quotes.get(self._current_symbol)
        if q_now and q_now.ts > 0:
            data_time = datetime.fromtimestamp(q_now.ts).strftime("%H:%M:%S")
            self.status_right.setText(f"更新 {now} · 行情 {data_time}")
        else:
            self.status_right.setText(f"更新 {now}")
        self._check_alerts(quotes)
        if self._pending_refresh:
            self._pending_refresh = False
            QTimer.singleShot(0, self.refresh_quotes)

    # ---------------- 风控：强平 / 止盈止盈 -------------
    def _run_risk_checks(self):
        events = self.trader.check_risk(self._prices)
        for ev in events:
            rec = ev.get("record")
            if ev["type"] == "liq":
                msg = f"{ev['symbol']} 触发强平 @ ${fmt_price(ev['price'])}"
                if rec:
                    msg += f"，净盈亏 {fmt_signed_money(rec.pnl)}" + ("（穿仓）" if rec.bankrupt else "")
                kind = "强平"
            elif ev["type"] == "tp":
                msg = f"{ev['symbol']} 触发止盈 @ ${fmt_price(ev['price'])}"
                if rec:
                    msg += f"，净盈亏 {fmt_signed_money(rec.pnl)}"
                kind = "止盈"
            else:
                msg = f"{ev['symbol']} 触发止损 @ ${fmt_price(ev['price'])}"
                if rec:
                    msg += f"，净盈亏 {fmt_signed_money(rec.pnl)}"
                kind = "止损"

            self.storage.add_alert(ev["symbol"], kind, msg)
            self.status_right.setText(msg)
            if self.tray:
                self.tray.notify(f"{kind}通知", msg, 10000)

        if events:
            self.trade.refresh_account(self._prices)
            self.trade.refresh_positions(self.trader.positions(), self._prices)
            self.refresh_history_dialog()

        # 强平预警
        now = time.time()
        cooldown = config.强平预警冷却分钟 * 60
        for w in self.trader.liquidation_warnings(self._prices):
            if now - self._liq_warn_cooldown.get(w["symbol"], 0) < cooldown:
                continue
            self._liq_warn_cooldown[w["symbol"]] = now
            msg = (f"{w['symbol']} 距强平仅 {w['distance']:.2f}%"
                   f"（强平价 ${fmt_price(w['liq'])}）")
            self.storage.add_alert(w["symbol"], "预警", msg)
            if self.tray:
                self.tray.notify("强平预警", msg, 8000)

    def _on_quotes_error(self, err: str):
        self._refreshing = False
        self.status_right.setText(f"刷新失败 {datetime.now():%H:%M:%S}")
        log.warning("报价刷新失败：%s", err)
        if self._pending_refresh:
            self._pending_refresh = False
            QTimer.singleShot(0, self.refresh_quotes)

    def _on_chart_loaded(self, symbol: str, interval: str, n: int):
        self.status_right.setText(f"{symbol} · {interval} · {n} 根 · "
                                  f"{datetime.now():%H:%M:%S}")

    def _on_chart_error(self, err: str):
        self.status_right.setText("K线加载失败")
        log.warning("K线加载失败：%s", err)

    def _auto_reload_chart(self):
        if self.isVisible() and self._current_symbol:
            self.chart.reload()

    # ---------------- 跌幅提醒 ----------------
    def _check_alerts(self, quotes: dict):
        if self._alerts_paused:
            return
        threshold = abs(config.跌幅提醒阈值)
        cooldown = config.跌幅提醒冷却分钟 * 60
        now = time.time()

        for symbol, q in quotes.items():
            if not q.ok or q.change_pct > -threshold:
                continue
            last = self._alert_cooldown.get(symbol, 0)
            if now - last < cooldown:
                continue
            self._alert_cooldown[symbol] = now
            msg = f"{symbol} 日内跌幅 {q.change_pct:.2f}%（阈值 -{threshold:.2f}%）"
            self.status_right.setText(msg)
            if self.tray:
                self.tray.notify("跌幅提醒", msg, 8000)
            self.storage.add_alert(symbol, "跌幅", msg)

    def set_alerts_paused(self, paused: bool):
        self._alerts_paused = paused
        self.status_left.setText("提醒已暂停" if paused else "模拟盘 · USD")
        if self.tray and self.tray.act_pause.isChecked() != paused:
            self.tray.act_pause.blockSignals(True)
            self.tray.act_pause.setChecked(paused)
            self.tray.act_pause.blockSignals(False)
        act = getattr(self.trade, "act_pause", None)
        if act is not None and act.isChecked() != paused:
            act.blockSignals(True)
            act.setChecked(paused)
            act.blockSignals(False)

    def open_alert_settings(self):
        value, ok = QInputDialog.getDouble(
            self, "跌幅提醒",
            "当自选股日内跌幅 ≥ 该百分比时提醒：",
            config.跌幅提醒阈值, 0.1, 100.0, 1)
        if not ok:
            return
        config.跌幅提醒阈值 = value
        self.settings.setValue("alerts/threshold", float(value))
        self.settings.sync()
        self._alert_cooldown.clear()
        self.status_right.setText(
            f"跌幅提醒阈值 {value:.1f}%（本次运行有效，也可改 config.py）")

    # ---------------- 交易 ----------------
    def on_trade_requested(self, order: dict):
        symbol = order["symbol"]
        price = float(self._prices.get(symbol) or self.trade.last_price or 0)
        try:
            result = self.trader.place_order(
                symbol, order["side"], order["qty"], order["leverage"], price,
                order.get("tp", ""), order.get("sl", ""), confirm_reverse=True)

            if result.get("need_confirm"):
                reply = QMessageBox.question(
                    self, "反手确认", result["msg"],
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if reply != QMessageBox.StandardButton.Yes:
                    return
                result = self.trader.place_order(
                    symbol, order["side"], order["qty"], order["leverage"], price,
                    order.get("tp", ""), order.get("sl", ""), confirm_reverse=False)
        except ValueError as e:
            QMessageBox.warning(self, "下单失败", str(e))
            return
        except Exception as e:  # noqa: BLE001
            log.exception("下单异常")
            QMessageBox.warning(self, "下单失败", f"{type(e).__name__}: {e}")
            return

        if not result.get("ok"):
            QMessageBox.warning(self, "下单失败", result.get("msg", "未知错误"))
            return

        self.trade.qty_edit.clear()
        self.trade.tp_edit.clear()
        self.trade.sl_edit.clear()
        self.trade.refresh_account(self._prices)
        self.trade.refresh_positions(self.trader.positions(), self._prices)
        self.refresh_history_dialog()
        self.status_right.setText("成交 " + datetime.now().strftime("%H:%M:%S"))
        if self.tray:
            self.tray.notify("模拟盘成交", result["msg"], 6000)

    def on_close_position(self, symbol: str):
        pos = self.trader.positions().get(symbol)
        if not pos:
            return
        price = float(self._prices.get(symbol) or pos.avg_price)
        reply = QMessageBox.question(
            self, "平仓确认",
            f"以最新价 ${price:,.4g} 平掉 {symbol} "
            f"{'多' if pos.is_long else '空'}单 {pos.qty:g}？\n"
            "（止盈/止损将同时作废）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        rec = self.trader.close_position(symbol, price, "手动")
        if rec:
            self.storage.add_alert(symbol, "手动平仓",
                                   f"{symbol} 手动平仓，净盈亏 {fmt_signed_money(rec.pnl)}")
            self.trade.refresh_account(self._prices)
            self.trade.refresh_positions(self.trader.positions(), self._prices)
            self.refresh_history_dialog()
            self.status_right.setText(f"{symbol} 已平仓 {fmt_signed_money(rec.pnl)}")

    def on_edit_tpsl(self, symbol: str):
        pos = self.trader.positions().get(symbol)
        if not pos:
            return
        tp_text, ok = QInputDialog.getText(
            self, f"{symbol} 止盈",
            "止盈价或百分比（如 5% / 360），留空 = 取消止盈：",
            text=("" if not pos.tp else f"{pos.tp:g}"))
        if not ok:
            return
        sl_text, ok = QInputDialog.getText(
            self, f"{symbol} 止损",
            "止损价或百分比（如 3% / 320），留空 = 取消止损：",
            text=("" if not pos.sl else f"{pos.sl:g}"))
        if not ok:
            return
        try:
            r = self.trader.set_tpsl(symbol, tp_text, sl_text)
        except ValueError as e:
            QMessageBox.warning(self, "设置失败", str(e))
            return
        self.trade.refresh_positions(self.trader.positions(), self._prices)
        tp = f"${r['tp']:,.4g}" if r["tp"] else "无"
        sl = f"${r['sl']:,.4g}" if r["sl"] else "无"
        self.status_right.setText(f"{symbol} 止盈 {tp} · 止损 {sl}")

    def open_history(self):
        if self._history_dialog is None:
            self._history_dialog = HistoryDialog(self.storage, self)
        self._history_dialog.refresh()
        self._history_dialog.show()
        self._history_dialog.raise_()
        self._history_dialog.activateWindow()

    def refresh_history_dialog(self):
        if self._history_dialog is not None and self._history_dialog.isVisible():
            self._history_dialog.refresh()

    def open_settings(self):
        dlg = SettingsDialog(self.storage, self.trader, self._prices, self)
        dlg.resetRequested.connect(self.on_reset_account)
        dlg.historyCleared.connect(self.refresh_history_dialog)
        dlg.exec()
        self.trade.refresh_account(self._prices)

    def on_reset_account(self, amount: float):
        trades = self.trader.reset_account(self._prices, amount)
        self.trade.refresh_account(self._prices)
        self.trade.refresh_positions(self.trader.positions(), self._prices)
        self.refresh_history_dialog()
        msg = f"账户已重置为 {fmt_money(amount)}，平仓 {len(trades)} 个"
        self.status_right.setText(msg)
        self.storage.add_alert("-", "重置", msg)
        if self.tray:
            self.tray.notify("账户已重置", msg, 5000)

    # ---------------- 窗口/托盘 ----------------
    def closeEvent(self, event):
        if self._quitting or not self.tray:
            event.accept()
            return
        event.ignore()
        self.hide()
        if not self._close_hint_shown:
            self._close_hint_shown = True
            self.tray.notify("仍在后台运行",
                             "程序已最小化到托盘。右键托盘图标可退出。", 5000)

    def showEvent(self, event):
        super().showEvent(event)
        self.quote_timer.setInterval(int(config.刷新间隔_可见 * 1000))
        if not self._sizes_applied:
            self._sizes_applied = True
            sizes = self._saved_sizes or [250, 860, 330]
            QTimer.singleShot(0, lambda: self.splitter.setSizes(sizes))

    def hideEvent(self, event):
        super().hideEvent(event)
        self.quote_timer.setInterval(int(config.刷新间隔_托盘 * 1000))
        self._save_ui_state()

    def prepare_quit(self):
        self._quitting = True
        self._save_ui_state()
        self.quote_timer.stop()
        self.chart_timer.stop()

    # ---------------- UI 状态持久化 ----------------
    def _restore_ui_state(self):
        geo = self.settings.value("ui/geometry")
        if geo is not None:
            self.restoreGeometry(geo)

        sizes = self.settings.value("ui/splitter")
        self._saved_sizes = None
        try:
            if sizes and len(sizes) == 3:
                self._saved_sizes = [max(80, int(x)) for x in sizes]
        except (TypeError, ValueError):
            self._saved_sizes = None

        thr = self.settings.value("alerts/threshold")
        if thr is not None:
            try:
                config.跌幅提醒阈值 = float(thr)
            except (TypeError, ValueError):
                pass

    def _save_ui_state(self):
        try:
            self.settings.setValue("ui/geometry", self.saveGeometry())
            self.settings.setValue("ui/splitter", self.splitter.sizes())
            self.settings.setValue("alerts/threshold", float(config.跌幅提醒阈值))
            self.settings.sync()
        except Exception as e:  # noqa: BLE001
            log.warning("保存界面状态失败：%s", e)

    def show_window(self):
        self.showNormal()
        self.activateWindow()
        self.raise_()
