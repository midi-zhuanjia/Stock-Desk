# -*- coding: utf-8 -*-
"""美股数据源：新浪财经（免 Key，国内网络稳定）

- 日线：US_MinKService.getDailyK（含全部历史，前复权）
- 分钟：US_MinKService.getMinK（type=1/5/15/30/60，约 1000 根）
- 周线：由日线本地合成
- 报价：hq.sinajs.cn（延时约 15 分钟）
"""
import json
import logging
import re
import time
from datetime import datetime

import requests

import config
from core.models import Candle, Quote
from .base import DataSource

log = logging.getLogger(__name__)

_JSONP_BASE = "https://stock.finance.sina.com.cn/usstock/api/jsonp.php/x/"
_MIN_TYPE = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60}
_JSONP_RE = re.compile(r"\(\s*(\[.*\]|\{.*\})\s*\)", re.S)
_QUOTE_RE = re.compile(r'var hq_str_gb_([a-zA-Z0-9\.\-\$]+)="([^"]*)"')
_EXT_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})\s*(AM|PM)", re.I)


def _session_of(parts: list[str]) -> str:
    """根据盘后/盘前成交时间判断当前时段（美东时间）"""
    if len(parts) <= 24:
        return ""
    m = _EXT_TIME_RE.search(parts[24] or "")
    if not m:
        return ""
    hour = int(m.group(1)) % 12
    if m.group(3).upper() == "PM":
        hour += 12
    minutes = hour * 60 + int(m.group(2))
    if 4 * 60 <= minutes < 9 * 60 + 30:
        return "盘前"
    if 9 * 60 + 30 <= minutes < 16 * 60:
        return "盘中"
    if 16 * 60 <= minutes < 20 * 60:
        return "盘后"
    return ""


def _parse_jsonp(txt: str):
    m = _JSONP_RE.search(txt)
    if not m:
        return None
    return json.loads(m.group(1))


class SinaSource(DataSource):
    name = "sina"

    def __init__(self, proxy: str | None = None, timeout: int = 15):
        self.timeout = timeout or config.请求超时
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Referer": "https://finance.sina.com.cn",
        })
        proxy = proxy if proxy is not None else config.HTTP代理
        if proxy:
            self.session.proxies.update({"http": proxy, "https": proxy})
        # 日线整段缓存（新浪一次返回全部历史，避免反复下载）
        self._daily_cache: dict[str, tuple[float, list[Candle]]] = {}

    def clear_cache(self):
        """用户点“刷新”时清空缓存，保证拿到最新数据"""
        self._daily_cache.clear()

    # ---------------- 内部 ----------------
    def _json(self, path: str, params: dict):
        r = self.session.get(_JSONP_BASE + path, params=params, timeout=self.timeout)
        r.raise_for_status()
        data = _parse_jsonp(r.text)
        if data is None:
            raise RuntimeError(f"新浪返回格式异常：{r.text[:80]}")
        if isinstance(data, dict) and data.get("__ERROR"):
            raise RuntimeError(f"新浪接口错误：{data.get('__ERRORMSG')}")
        return data

    def _daily(self, symbol: str) -> list[Candle]:
        key = symbol.upper()
        hit = self._daily_cache.get(key)
        if hit and time.time() - hit[0] < 300:
            return hit[1]

        rows = self._json("US_MinKService.getDailyK", {"symbol": key})
        out: list[Candle] = []
        for row in rows:
            try:
                ts = int(datetime.strptime(row["d"], "%Y-%m-%d").timestamp())
                out.append(Candle(
                    ts=ts,
                    open=float(row["o"]), high=float(row["h"]),
                    low=float(row["l"]), close=float(row["c"]),
                    volume=float(row.get("v") or 0),
                ))
            except (KeyError, ValueError):
                continue
        self._daily_cache[key] = (time.time(), out)
        return out

    @staticmethod
    def _to_weekly(daily: list[Candle], limit: int) -> list[Candle]:
        buckets: dict[tuple, list[Candle]] = {}
        for c in daily:
            dt = datetime.fromtimestamp(c.ts)
            iso = dt.isocalendar()
            buckets.setdefault((iso[0], iso[1]), []).append(c)
        out: list[Candle] = []
        for _, group in sorted(buckets.items()):
            out.append(Candle(
                ts=group[-1].ts,
                open=group[0].open,
                high=max(g.high for g in group),
                low=min(g.low for g in group),
                close=group[-1].close,
                volume=sum(g.volume for g in group),
            ))
        return out[-limit:]

    def _minute(self, symbol: str, tp: int) -> list[Candle]:
        rows = self._json("US_MinKService.getMinK", {"symbol": symbol.upper(), "type": str(tp)})
        out: list[Candle] = []
        for row in rows:
            try:
                ts = int(datetime.strptime(row["d"], "%Y-%m-%d %H:%M:%S").timestamp())
                out.append(Candle(
                    ts=ts,
                    open=float(row["o"]), high=float(row["h"]),
                    low=float(row["l"]), close=float(row["c"]),
                    volume=float(row.get("v") or 0),
                ))
            except (KeyError, ValueError):
                continue
        out.sort(key=lambda c: c.ts)
        return out

    # ---------------- 对外接口 ----------------
    def get_candles(self, symbol: str, interval: str = "1d", limit: int = 300) -> list[Candle]:
        interval = interval.lower()
        if interval == "1d":
            return self._daily(symbol)[-limit:]
        if interval == "1wk":
            return self._to_weekly(self._daily(symbol), limit)
        tp = _MIN_TYPE.get(interval)
        if tp is None:
            raise RuntimeError(f"不支持的周期：{interval}")
        return self._minute(symbol, tp)[-limit:]

    def get_quote(self, symbol: str) -> Quote:
        quotes = self.get_quotes([symbol])
        return quotes.get(symbol, Quote(symbol=symbol, ok=False, source="sina: 无数据"))

    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        if not symbols:
            return {}
        index = {s.lower(): s for s in symbols}
        url = "https://hq.sinajs.cn/list=" + ",".join(f"gb_{k}" for k in index)
        r = self.session.get(url, timeout=self.timeout)
        r.encoding = "gbk"

        out: dict[str, Quote] = {}
        for code, body in _QUOTE_RE.findall(r.text):
            symbol = index.get(code.lower(), code.upper())
            parts = body.split(",")
            if len(parts) < 27 or not parts[1]:
                out[symbol] = Quote(symbol=symbol, ok=False, source="sina: 无报价")
                continue
            try:
                last = float(parts[1])
                pct_raw = float(parts[2]) if parts[2] else 0.0
                prev = float(parts[26]) if parts[26] else 0.0
            except ValueError:
                out[symbol] = Quote(symbol=symbol, ok=False, source="sina: 解析失败")
                continue
            if prev <= 0 and last > 0:
                prev = last

            # 盘前/盘后价（美股）：指数 21 为盘前/盘后成交价，24 为对应美东时间
            ext_price = 0.0
            if len(parts) > 21 and parts[21]:
                try:
                    ext_price = float(parts[21])
                except ValueError:
                    ext_price = 0.0
            session = _session_of(parts)
            extended = (session in ("盘前", "盘后") and ext_price > 0
                        and abs(ext_price - last) > 1e-9)
            price = ext_price if extended else last

            pct = (price - prev) / prev * 100.0 if prev > 0 else pct_raw

            ts = int(time.time())
            try:
                ts = int(datetime.strptime(parts[3], "%Y-%m-%d %H:%M:%S").timestamp())
            except (ValueError, IndexError):
                pass

            out[symbol] = Quote(symbol=symbol, last=price, prev_close=prev,
                                change_pct=pct, ts=ts, ok=price > 0,
                                source="sina", session=session,
                                extended=extended)

        for s in symbols:
            out.setdefault(s, Quote(symbol=s, ok=False, source="sina: 未返回"))
        return out
