# -*- coding: utf-8 -*-
"""美股（币安代币化股票，如 AAPL -> AAPLBUSDT）

- 24 小时连续交易，公开行情接口无需 API Key
- 仅支持币安已上架的大盘股/ETF；不存在的代码自动回退新浪
"""
import logging
import threading

from core.models import Candle, Quote
from .base import DataSource
from .binance import BinanceSource

log = logging.getLogger(__name__)

# 常用美股/ETF -> 币安代币化股票代码（无则自动回退新浪）
_STATIC_BASE = {
    "AAPL": "AAPLB", "TSLA": "TSLAB", "NVDA": "NVDAB", "MSFT": "MSFTB",
    "AMZN": "AMZNB", "GOOGL": "GOOGLB", "META": "METAB", "COIN": "COINB",
    "MSTR": "MSTRB", "QQQ": "QQQB", "SPY": "SPYB", "TQQQ": "TQQQB",
    "SQQQ": "SQQQB",
}


class BinanceStockSource(DataSource):
    name = "binance-stock"

    def __init__(self, binance: BinanceSource):
        self.binance = binance
        self._pair_cache: dict[str, str | None] = {}
        self._lock = threading.Lock()

    # ---------------- 代码映射 ----------------
    def pair(self, symbol: str) -> str | None:
        s = symbol.upper().replace("/", "").replace("-", "")
        with self._lock:
            if s in self._pair_cache:
                return self._pair_cache[s]

        if s.endswith("USDT"):
            cand = s
        elif s in _STATIC_BASE:
            cand = _STATIC_BASE[s] + "USDT"
        else:
            cand = s + "BUSDT"

        # 未知代码：用一次轻量报价验证代币是否存在
        if s in _STATIC_BASE or s.endswith("USDT"):
            with self._lock:
                self._pair_cache[s] = cand
            return cand

        try:
            self.binance._get("/api/v3/ticker/24hr", {"symbol": cand}, timeout=6)
            result = cand
        except Exception:  # noqa: BLE001
            result = None
        with self._lock:
            self._pair_cache[s] = result
        return result

    def has(self, symbol: str) -> bool:
        try:
            return self.pair(symbol) is not None
        except Exception:  # noqa: BLE001
            return False

    # ---------------- 行情 ----------------
    def get_candles(self, symbol: str, interval: str = "1d", limit: int = 300) -> list[Candle]:
        pair = self.pair(symbol)
        if not pair:
            raise RuntimeError(f"币安没有 {symbol} 对应的美股代币")
        return self.binance.get_candles(pair, interval, limit)

    def get_quote(self, symbol: str) -> Quote:
        pair = self.pair(symbol)
        if not pair:
            raise RuntimeError(f"币安没有 {symbol} 对应的美股代币")
        q = self.binance.get_quote(pair)
        q.symbol = symbol
        q.source = "binance-stock"
        return q

    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        pairs: dict[str, str] = {}
        for s in symbols:
            p = self.pair(s)
            if p:
                pairs[s] = p
        if not pairs:
            return {}
        raw = self.binance.get_quotes(list(pairs.values()))
        by_pair = {q.symbol: q for q in raw.values()}
        out: dict[str, Quote] = {}
        for s, p in pairs.items():
            q = by_pair.get(p)
            if q:
                q.symbol = s
                q.source = "binance-stock"
                out[s] = q
        return out
