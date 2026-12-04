# -*- coding: utf-8 -*-
"""系统托盘：关窗后最小化到这里，右键菜单可退出"""
import logging

from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

import config
from core import autostart

log = logging.getLogger(__name__)


class TrayIcon(QSystemTrayIcon):
    def __init__(self, window, app, icon, parent=None):
        super().__init__(icon, parent)
        self.window = window
        self.app = app
        self.setToolTip(config.程序名称)
        self._build_menu()
        self.activated.connect(self._on_activated)
        self.messageClicked.connect(self.show_window)

    def _build_menu(self):
        menu = QMenu()

        self.act_show = menu.addAction("显示主窗口")
        self.act_show.triggered.connect(self.show_window)

        menu.addSeparator()
        self.act_refresh = menu.addAction("立即刷新")
        self.act_refresh.triggered.connect(self.window.refresh_all)

        self.act_pause = menu.addAction("暂停提醒")
        self.act_pause.setCheckable(True)
        self.act_pause.toggled.connect(self._on_pause_alerts)

        menu.addSeparator()
        self.act_startup = menu.addAction("开机自启")
        self.act_startup.setCheckable(True)
        self.act_startup.setChecked(autostart.is_enabled())
        self.act_startup.toggled.connect(self._on_startup_toggled)

        self.act_settings = menu.addAction("账户设置…")
        self.act_settings.triggered.connect(self.window.open_settings)

        self.act_alert = menu.addAction("跌幅提醒设置…")
        self.act_alert.triggered.connect(self.window.open_alert_settings)

        menu.addSeparator()
        quit_act = menu.addAction("退出")
        quit_act.triggered.connect(self.quit_app)

        self.setContextMenu(menu)

    # ---------------- 事件 ----------------
    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def _on_pause_alerts(self, checked: bool):
        self.window.set_alerts_paused(checked)

    def _on_startup_toggled(self, checked: bool):
        ok = autostart.set_enabled(checked)
        if not ok:
            self.act_startup.blockSignals(True)
            self.act_startup.setChecked(not checked)
            self.act_startup.blockSignals(False)
            self.notify("设置失败", "无法写入开机启动项，请检查权限。")

    def show_window(self):
        self.window.showNormal()
        self.window.activateWindow()
        self.window.raise_()

    def quit_app(self):
        self.window.prepare_quit()
        self.hide()
        self.app.quit()

    def notify(self, title: str, message: str, msecs: int = 6000):
        if not config.提醒弹窗:
            return
        try:
            self.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, msecs)
        except Exception as e:  # noqa: BLE001
            log.warning("托盘通知失败：%s", e)
