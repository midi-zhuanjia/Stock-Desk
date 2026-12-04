# -*- coding: utf-8 -*-
"""数据源路由 + 缓存（省请求、防限频）"""
import logging
import threading
import time

import config
from core.models import Candle, Quote
from .base import is_crypto
from .binance import BinanceSource
from .binance_stock import BinanceStockSource
from .sina import SinaSource

log = logging.getLogger(__name__)


class Registry:
    """统一入口：按代码自动路由到美股 / 加密数据源，并做短时缓存"""

    def __init__(self):
        self.stocks = SinaSource(proxy=config.HTTP代理)
        self.binance = BinanceSource(proxy=config.HTTP代理)
        self.stock_tokens = BinanceStockSource(self.binance)
        self._cache: dict[tuple[str, str], tuple[float, list[Candle]]] = {}
        self._quote_cache: dict[str, tuple[float, Quote]] = {}
        self._lock = threading.Lock()

    # ---------- 工具 ----------
    def source_name(self, symbol: str) -> str:
        if is_crypto(symbol):
            return "binance"
        return "binance-stock" if config.美股数据源 == "binance" else "sina"

    @staticmethod
    def normalize(symbol: str) -> str:
        return symbol.upper().strip()

    # ---------- K 线 ----------
    def get_candles(self, symbol: str, interval: str, limit: int = 300) -> list[Candle]:
        symbol = self.normalize(symbol)
        key = (symbol, interval)

        with self._lock:
            hit = self._cache.get(key)
            if hit and hit[0] > time.time():
                return hit[1]

        data: list[Candle] = []
        errors: list[str] = []

        if is_crypto(symbol):
            try:
                data = self.binance.get_candles(symbol, interval, limit)
            except Exception as e:  # noqa: BLE001
                errors.append(f"binance: {e}")
                log.warning("币安K线失败 %s %s: %s", symbol, interval, e)
        else:
            if config.美股数据源 == "binance" and self.stock_tokens.has(symbol):
                try:
                    data = self.stock_tokens.get_candles(symbol, interval, limit)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"binance-stock: {e}")
                    log.warning("币安美股K线失败 %s %s: %s", symbol, interval, e)
            if not data:
                try:
                    data = self.stocks.get_candles(symbol, interval, limit)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"sina: {e}")
                    log.warning("新浪K线失败 %s %s: %s", symbol, interval, e)

        if not data:
            raise RuntimeError("获取K线失败：" + (" | ".join(errors) or "返回为空"))

        ttl = config.K线缓存秒.get(interval, 60)
        with self._lock:
            self._cache[key] = (time.time() + ttl, data)
        return data

    def invalidate(self, symbol: str | None = None):
        with self._lock:
            if symbol is None:
                self._cache.clear()
                self._quote_cache.clear()
            else:
                s = self.normalize(symbol)
                self._cache = {k: v for k, v in self._cache.items() if k[0] != s}
                self._quote_cache.pop(s, None)
        try:
            self.stocks.clear_cache()
        except Exception:  # noqa: BLE001
            pass

    # ---------- 报价 ----------
    def get_quote(self, symbol: str, max_age: float = 3.0) -> Quote:
        symbol = self.normalize(symbol)

        with self._lock:
            hit = self._quote_cache.get(symbol)
            if hit and time.time() - hit[0] < max_age:
                return hit[1]

        try:
            if is_crypto(symbol):
                q = self.binance.get_quote(symbol)
            elif config.美股数据源 == "binance" and self.stock_tokens.has(symbol):
                q = self.stock_tokens.get_quote(symbol)
            else:
                q = self.stocks.get_quote(symbol)
        except Exception as e:  # noqa: BLE001
            q = Quote(symbol=symbol, ok=False, source=str(e))

        with self._lock:
            self._quote_cache[symbol] = (time.time(), q)
        return q

    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        symbols = [self.normalize(s) for s in symbols]
        crypto = [s for s in symbols if is_crypto(s)]
        stocks = [s for s in symbols if not is_crypto(s)]

        result: dict[str, Quote] = {}

        if crypto:
            try:
                result.update(self.binance.get_quotes(crypto))
            except Exception as e:  # noqa: BLE001
                log.warning("加密批量报价失败：%s", e)
                result.update({s: Quote(symbol=s, ok=False, source=str(e)) for s in crypto})

        if stocks:
            token_syms: list[str] = []
            if config.美股数据源 == "binance":
                token_syms = [s for s in stocks if self.stock_tokens.has(s)]
            others = [s for s in stocks if s not in token_syms]

            if token_syms:
                try:
                    result.update(self.stock_tokens.get_quotes(token_syms))
                except Exception as e:  # noqa: BLE001
                    log.warning("币安美股批量报价失败：%s", e)
                    others.extend(token_syms)

            if others:
                try:
                    result.update(self.stocks.get_quotes(others))
                except Exception as e:  # noqa: BLE001
                    log.warning("新浪批量报价失败：%s", e)
                    result.update({s: Quote(symbol=s, ok=False, source=str(e))
                                   for s in others})

        now = time.time()
        with self._lock:
            for s, q in result.items():
                self._quote_cache[s] = (now, q)
        return result


registry = Registry()
