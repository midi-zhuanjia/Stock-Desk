# -*- coding: utf-8 -*-
"""程序入口：单实例 + 托盘 + 主窗口"""
import logging
import sys
from logging.handlers import RotatingFileHandler

from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

import config
from core import autostart
from core.icon import make_icon
from core.storage import Storage
from ui.main_window import MainWindow
from ui.tray import TrayIcon

log = logging.getLogger(__name__)

SERVER_NAME = "StockDesk_SingleInstance_v1"


def setup_logging():
    config.日志目录.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    file_handler = RotatingFileHandler(
        config.日志目录 / "app.log", maxBytes=5 * 1024 * 1024,
        backupCount=2, encoding="utf-8",
    )
    file_handler.setFormatter(fmt)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(file_handler)

    if sys.stdout is not None:          # pythonw 下没有 stdout
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        root.addHandler(console)

    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)


class InstanceGuard:
    """单实例：再次双击时唤起已有窗口"""

    def __init__(self, on_show):
        self.on_show = on_show
        self.server: QLocalServer | None = None
        self._conns = []

    def try_acquire(self) -> bool:
        sock = QLocalSocket()
        sock.connectToServer(SERVER_NAME)
        if sock.waitForConnected(250):
            sock.write(b"show")
            sock.flush()
            sock.waitForBytesWritten(250)
            sock.disconnectFromServer()
            return False

        QLocalServer.removeServer(SERVER_NAME)
        self.server = QLocalServer()
        if not self.server.listen(SERVER_NAME):
            log.warning("单实例监听失败，继续启动：%s", self.server.errorString())
            return True
        self.server.newConnection.connect(self._on_new_connection)
        return True

    def _on_new_connection(self):
        conn = self.server.nextPendingConnection() if self.server else None
        if not conn:
            return
        self._conns.append(conn)
        conn.readyRead.connect(lambda c=conn: self._handle(c))

    def _handle(self, conn):
        try:
            conn.readAll()
            self.on_show()
        finally:
            try:
                conn.disconnectFromServer()
            except Exception:  # noqa: BLE001
                pass


def main() -> int:
    setup_logging()

    app = QApplication(sys.argv)
    app.setApplicationName("StockDesk")
    app.setApplicationDisplayName(config.程序名称)
    app.setQuitOnLastWindowClosed(False)

    icon = make_icon()
    app.setWindowIcon(icon)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "缺少系统托盘",
                             "当前系统托盘不可用，程序无法在后台运行。")
        return 1

    try:
        config.数据目录.mkdir(parents=True, exist_ok=True)
        storage = Storage(config.数据目录 / "app.db", config.初始资金)
    except Exception as e:  # noqa: BLE001
        QMessageBox.critical(None, "初始化失败", f"数据库初始化失败：\n{e}")
        return 1

    window = MainWindow(storage)

    guard = None
    if config.单实例:
        guard = InstanceGuard(window.show_window)
        if not guard.try_acquire():
            log.info("已有实例在运行，唤起现有窗口")
            return 0
        window._instance_guard = guard      # 保持引用，防止被回收

    tray = TrayIcon(window, app, icon)
    tray.show()
    window.set_tray(tray)

    if config.开机自启 and not autostart.is_enabled():
        autostart.set_enabled(True)

    if config.启动即最小化:
        tray.notify("已在后台运行", "双击托盘图标可打开主窗口。", 4000)
    else:
        window.show()

    log.info("程序启动完成")
    try:
        code = app.exec()
    finally:
        tray.hide()
        storage.close()
        log.info("程序退出")
    return code


if __name__ == "__main__":
    sys.exit(main())
