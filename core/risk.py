# -*- coding: utf-8 -*-
"""风险计算：维持保证金率、强平价、触发判断"""
import config


def mmr_for(leverage: float) -> float:
    """按杠杆分档取维持保证金率（杠杆越大，维持率越低）"""
    lev = float(leverage or 1)
    for cap in sorted(config.维持保证金率表):
        if lev <= cap:
            return float(config.维持保证金率表[cap])
    return float(config.维持保证金率表[max(config.维持保证金率表)])


def liq_price(side: str, entry: float, leverage: float, mmr: float | None = None) -> float:
    """逐仓强平价（近似，含维持保证金率）

    多头：entry * (1 - 1/L + mmr)
    空头：entry * (1 + 1/L - mmr)
    """
    if entry <= 0 or leverage <= 0:
        return 0.0
    m = mmr_for(leverage) if mmr is None else mmr
    lev = float(leverage)
    if side == "long":
        return max(0.0, entry * (1.0 - 1.0 / lev + m))
    return max(0.0, entry * (1.0 + 1.0 / lev - m))


def distance_to_liq(side: str, entry: float, leverage: float, last: float) -> float:
    """距强平百分比（正数表示还有多少空间）"""
    liq = liq_price(side, entry, leverage)
    if last <= 0 or liq <= 0:
        return 0.0
    if side == "long":
        return (last - liq) / last * 100.0
    return (liq - last) / last * 100.0


def hit_liquidation(side: str, entry: float, leverage: float, last: float) -> bool:
    liq = liq_price(side, entry, leverage)
    if liq <= 0 or last <= 0:
        return False
    return last <= liq if side == "long" else last >= liq


def hit_tp(side: str, tp: float | None, last: float) -> bool:
    if not tp or last <= 0:
        return False
    return last >= tp if side == "long" else last <= tp


def hit_sl(side: str, sl: float | None, last: float) -> bool:
    if not sl or last <= 0:
        return False
    return last <= sl if side == "long" else last >= sl
