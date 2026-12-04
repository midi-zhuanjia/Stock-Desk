# -*- coding: utf-8 -*-
"""数据结构定义"""
from dataclasses import dataclass
from datetime import datetime


@dataclass(slots=True)
class Candle:
    """一根 K 线（时间戳为本地时区的 epoch 秒）"""
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass(slots=True)
class Quote:
    symbol: str
    last: float = 0.0
    prev_close: float = 0.0
    change_pct: float = 0.0
    ts: int = 0
    ok: bool = True
    source: str = ""
    session: str = ""        # 盘前 / 盘中 / 盘后 / 休市
    extended: bool = False   # 是否为盘前/盘后价


@dataclass
class Position:
    symbol: str
    side: str                 # "long" / "short"
    qty: float
    avg_price: float
    leverage: float
    margin: float
    tp: float | None = None
    sl: float | None = None
    opened_at: str = ""

    @property
    def is_long(self) -> bool:
        return self.side == "long"


@dataclass
class TradeRecord:
    symbol: str
    side: str
    qty: float
    leverage: float
    entry_price: float
    exit_price: float
    margin: float
    fee: float
    pnl: float
    pnl_pct: float
    liq_price: float
    opened_at: str
    closed_at: str
    close_reason: str          # 手动 / 止盈 / 止损 / 强平 / 反手 / 重置
    bankrupt: bool = False


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
