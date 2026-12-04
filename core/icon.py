# -*- coding: utf-8 -*-
"""程序图标（运行时绘制，免图片文件）"""
from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import QIcon, QPixmap, QPainter, QColor, QPen, QBrush, QLinearGradient


def make_icon(size: int = 256) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # 圆角深色底
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#16202f"))
    grad.setColorAt(1.0, QColor("#0b1018"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(grad))
    r = size * 0.22
    p.drawRoundedRect(QRectF(0, 0, size, size), r, r)

    # 两根蜡烛：红涨、绿跌
    s = size / 100.0
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    def candle(x: float, top: float, bottom: float, body_top: float, body_bottom: float,
               color: str):
        pen = QPen(QColor(color))
        pen.setWidthF(max(1.5, 2.2 * s))
        p.setPen(pen)
        p.drawLine(QPointF(x, top * s), QPointF(x, bottom * s))
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        bw = 11 * s
        p.drawRect(QRectF(x - bw / 2, min(body_top, body_bottom) * s,
                          bw, max(1.0, abs(body_bottom - body_top) * s)))

    candle(36, 26, 78, 40, 66, "#f6465d")   # 红
    candle(64, 34, 84, 46, 74, "#0ecb81")   # 绿

    p.end()
    return QIcon(pm)
