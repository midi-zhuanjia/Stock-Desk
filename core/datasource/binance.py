# -*- coding: utf-8 -*-
"""加密数据源：币安公开 REST 接口（无需 API Key）"""
import json
import logging
import time

import requests

import config
from core.models import Candle, Quote
from .base import DataSource, binance_pair

log = logging.getLogger(__name__)

_IV = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "1d": "1d", "1wk": "1w"}


class BinanceSource(DataSource):
    name = "binance"

    def __init__(self, base_url: str | None = None, proxy: str | None = None, timeout: int = 10):
        self.base = (base_url or config.加密接口域名).rstrip("/")
        self.timeout = timeout or config.请求超时
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "StockDesk/1.0"})
        proxy = proxy if proxy is not None else config.HTTP代理
        if proxy:
            self.session.proxies.update({"http": proxy, "https": proxy})

    def _get(self, path: str, params: dict | None = None, timeout: float | None = None):
        url = f"{self.base}{path}"
        r = self.session.get(url, params=params, timeout=timeout or self.timeout)
        if r.status_code == 451:
            raise RuntimeError("该区域被限制访问，可在 config.py 换域名或填代理")
        r.raise_for_status()
        return r.json()

    def get_candles(self, symbol: str, interval: str = "1d", limit: int = 300) -> list[Candle]:
        pair = binance_pair(symbol)
        raw = self._get(
            "/api/v3/klines",
            {"symbol": pair, "interval": _IV.get(interval, "1d"),
             "limit": max(1, min(int(limit), 1000))},
        )
        out: list[Candle] = []
        for k in raw:
            # [openTime, open, high, low, close, volume, closeTime, ...]
            out.append(
                Candle(
                    ts=int(k[0]) // 1000,
                    open=float(k[1]),
                    high=float(k[2]),
                    low=float(k[3]),
                    close=float(k[4]),
                    volume=float(k[5]),
                )
            )
        return out

    def get_quote(self, symbol: str) -> Quote:
        pair = binance_pair(symbol)
        d = self._get("/api/v3/ticker/24hr", {"symbol": pair})
        last = float(d.get("lastPrice", 0) or 0)
        prev = float(d.get("prevClosePrice", 0) or 0)
        pct = float(d.get("priceChangePercent", 0) or 0)
        if last <= 0:
            return Quote(symbol=symbol, ok=False, source="binance: 无报价")
        return Quote(symbol=symbol, last=last, prev_close=prev, change_pct=pct,
                     ts=int(time.time()), ok=True, source="binance")

    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        if not symbols:
            return {}
        pairs = [binance_pair(s) for s in symbols]
        try:
            data = self._get("/api/v3/ticker/24hr",
                             {"symbols": json.dumps(pairs, separators=(",", ":"))})
            by_pair = {d["symbol"]: d for d in data}
        except Exception as e:  # noqa: BLE001
            log.warning("批量报价失败，改为逐个请求：%s", e)
            return super().get_quotes(symbols)

        out: dict[str, Quote] = {}
        for s, pair in zip(symbols, pairs):
            d = by_pair.get(pair)
            if not d:
                out[s] = Quote(symbol=s, ok=False, source="binance: 未返回")
                continue
            out[s] = Quote(
                symbol=s,
                last=float(d.get("lastPrice", 0) or 0),
                prev_close=float(d.get("prevClosePrice", 0) or 0),
                change_pct=float(d.get("priceChangePercent", 0) or 0),
                ts=int(time.time()),
                ok=True,
                source="binance",
            )
        return out
