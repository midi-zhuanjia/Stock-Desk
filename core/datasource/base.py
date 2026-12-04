# -*- coding: utf-8 -*-
"""数据源抽象接口"""
import re
from abc import ABC, abstractmethod

from core.models import Candle, Quote

_CRYPTO_RE = re.compile(r"^([A-Z0-9]{2,10})[-/]?(USDT|USDC|USD)$")


def is_crypto(symbol: str) -> bool:
    """BTC-USD / BTCUSDT / ETH-USDT 都算加密"""
    return bool(_CRYPTO_RE.match(symbol.upper().strip()))


def binance_pair(symbol: str) -> str:
    """BTC-USD -> BTCUSDT, ETH-USDT -> ETHUSDT, SOLUSDT -> SOLUSDT"""
    s = symbol.upper().replace("/", "").replace("-", "")
    if s.endswith("USDC"):
        return s
    if s.endswith("USDT"):
        return s
    if s.endswith("USD"):
        return s + "T"
    return s


class DataSource(ABC):
    name = "base"

    @abstractmethod
    def get_candles(self, symbol: str, interval: str, limit: int) -> list[Candle]:
        ...

    @abstractmethod
    def get_quote(self, symbol: str) -> Quote:
        ...

    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        out = {}
        for s in symbols:
            try:
                out[s] = self.get_quote(s)
            except Exception as e:  # noqa: BLE001
                out[s] = Quote(symbol=s, ok=False, source=f"{self.name}: {e}")
        return out
