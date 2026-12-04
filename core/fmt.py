# -*- coding: utf-8 -*-
"""统一格式化：价格与金额（负数显示为 -$10.00）"""


def fmt_price(p: float) -> str:
    if p >= 1:
        return f"{p:,.2f}"
    return f"{p:.6f}".rstrip("0").rstrip(".")


def fmt_money(v: float) -> str:
    return f"{'-' if v < 0 else ''}${abs(v):,.2f}"


def fmt_signed_money(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}${abs(v):,.2f}"
