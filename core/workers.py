# -*- coding: utf-8 -*-
"""后台任务：网络请求全部放在线程池，避免界面卡顿"""
from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal


class WorkerSignals(QObject):
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)


class FuncWorker(QRunnable):
    """把任意函数丢到线程池执行，结果通过信号回主线程"""

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    def run(self):
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as e:  # noqa: BLE001
            try:
                self.signals.failed.emit(f"{type(e).__name__}: {e}")
            except RuntimeError:
                pass
        else:
            try:
                self.signals.finished.emit(result)
            except RuntimeError:   # 退出时信号对象可能已被销毁
                pass


def run_async(fn, on_done=None, on_error=None, *args, **kwargs):
    w = FuncWorker(fn, *args, **kwargs)
    if on_done:
        w.signals.finished.connect(on_done)
    if on_error:
        w.signals.failed.connect(on_error)
    QThreadPool.globalInstance().start(w)
    return w
