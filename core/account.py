# -*- coding: utf-8 -*-
"""模拟盘交易引擎：逐仓杠杆、多空、止盈止损、强平、历史仓位"""
import logging

import config
from core import risk
from core.datasource.base import is_crypto
from core.models import Position, TradeRecord, now_text

log = logging.getLogger(__name__)


def _level(text: str, entry: float, side: str, kind: str) -> float | None:
    """把 '5%' / '350' 解析成价格"""
    if text is None:
        return None
    t = str(text).strip().replace("％", "%").replace("，", ".")
    if not t:
        return None
    if t.endswith("%"):
        pct = abs(float(t[:-1])) / 100.0
        if kind == "tp":
            return entry * (1 + pct) if side == "long" else entry * (1 - pct)
        return entry * (1 - pct) if side == "long" else entry * (1 + pct)
    return float(t)


class Trader:
    def __init__(self, storage):
        self.storage = storage

    # ---------------- 查询 ----------------
    def positions(self) -> dict[str, Position]:
        return self.storage.get_positions()

    def summary(self, prices: dict[str, float] | None = None) -> dict:
        prices = prices or {}
        acc = self.storage.get_account()
        cash = float(acc.get("cash", 0.0))
        initial = float(acc.get("initial_balance", 0.0))
        realized = float(acc.get("realized_pnl", 0.0))

        margin = 0.0
        unrealized = 0.0
        for p in self.positions().values():
            margin += p.margin
            last = float(prices.get(p.symbol, 0) or 0)
            if last > 0:
                unrealized += p.qty * (last - p.avg_price) * (1 if p.is_long else -1)

        equity = cash + margin + unrealized
        return {
            "cash": cash,
            "margin": margin,
            "unrealized": unrealized,
            "equity": equity,
            "realized": realized,
            "initial": initial,
            "return_pct": (equity - initial) / initial * 100 if initial else 0.0,
        }

    # ---------------- 下单 ----------------
    def place_order(self, symbol: str, side: str, qty: float, leverage: float,
                    price: float, tp_text: str = "", sl_text: str = "",
                    confirm_reverse: bool = True) -> dict:
        symbol = symbol.upper().strip()
        qty = float(qty)
        leverage = float(leverage)

        if qty <= 0:
            raise ValueError("数量必须大于 0")
        if not is_crypto(symbol) and abs(qty - round(qty)) > 1e-9:
            raise ValueError("美股按整数股交易，请输入整数数量")
        if price <= 0:
            raise ValueError("暂无有效报价，无法成交")
        if leverage <= 0:
            raise ValueError("杠杆无效")

        # 滑点：买入略高、卖出略低
        fill = price * (1 + config.固定滑点) if side == "long" else price * (1 - config.固定滑点)

        pos = self.positions().get(symbol)
        trades: list[TradeRecord] = []

        # 反向仓位：先平后开
        if pos and pos.side != side:
            if not config.允许自动反手 and confirm_reverse:
                return {"ok": False, "need_confirm": True,
                        "msg": f"当前持有{'多' if pos.is_long else '空'}单，反向下单将先平仓，是否继续？"}
            close_qty = min(qty, pos.qty)
            rec = self.close_position(symbol, fill, "反手", qty=close_qty)
            if rec:
                trades.append(rec)
            qty = round(qty - close_qty, 10)
            if qty <= 1e-9:
                return {"ok": True, "trades": trades,
                        "msg": f"已按现价平掉 {close_qty:g}（反手）"}
            pos = self.positions().get(symbol)

        notional = qty * fill
        margin = notional / leverage
        fee = notional * config.手续费率
        acc = self.storage.get_account()
        cash = float(acc.get("cash", 0.0))
        need = margin + fee
        if cash + 1e-9 < need:
            return {"ok": False,
                    "msg": f"可用资金不足：需要 ${need:,.2f}，可用 ${cash:,.2f}"}

        tp = _level(tp_text, fill, side, "tp")
        sl = _level(sl_text, fill, side, "sl")
        self._validate_levels(side, fill, tp, sl)

        if pos:
            total_qty = pos.qty + qty
            avg = (pos.qty * pos.avg_price + qty * fill) / total_qty
            total_margin = pos.margin + margin
            eff_lev = total_qty * avg / total_margin if total_margin > 0 else leverage
            p = Position(symbol, side, total_qty, avg, eff_lev, total_margin,
                         tp if tp is not None else pos.tp,
                         sl if sl is not None else pos.sl,
                         pos.opened_at)
        else:
            p = Position(symbol, side, qty, fill, leverage, margin, tp, sl, now_text())

        self.storage.save_position(p)
        self.storage.set_account(cash - need)

        action = "买入/做多" if side == "long" else "卖出/做空"
        msg = (f"{action} {qty:g} @ ${fill:,.4g}\n"
               f"保证金 ${margin:,.2f}，手续费 ${fee:,.2f}")
        if p.tp or p.sl:
            parts = []
            if p.tp:
                parts.append(f"止盈 ${p.tp:,.4g}")
            if p.sl:
                parts.append(f"止损 ${p.sl:,.4g}")
            msg += "\n" + "，".join(parts)
        return {"ok": True, "msg": msg, "trades": trades}

    @staticmethod
    def _validate_levels(side: str, entry: float, tp: float | None, sl: float | None):
        if tp is not None:
            if (side == "long" and tp <= entry) or (side == "short" and tp >= entry):
                raise ValueError("止盈价方向不对（多单止盈应高于开仓价，空单应低于）")
        if sl is not None:
            if (side == "long" and sl >= entry) or (side == "short" and sl <= entry):
                raise ValueError("止损价方向不对（多单止损应低于开仓价，空单应高于）")

    # ---------------- 平仓 ----------------
    def close_position(self, symbol: str, price: float, reason: str = "手动",
                       qty: float | None = None,
                       exit_override: float | None = None) -> TradeRecord | None:
        pos = self.positions().get(symbol)
        if not pos:
            return None

        close_qty = pos.qty if qty is None else min(float(qty), pos.qty)
        if close_qty <= 0:
            return None
        ratio = close_qty / pos.qty
        exit_price = price if exit_override is None else exit_override
        if exit_price <= 0:
            exit_price = pos.avg_price

        direction = 1 if pos.is_long else -1
        pnl = close_qty * (exit_price - pos.avg_price) * direction
        fee = close_qty * exit_price * config.手续费率          # 本次平仓手续费
        open_fee = close_qty * pos.avg_price * config.手续费率   # 分摊的开仓手续费
        margin_part = pos.margin * ratio
        net = pnl - fee - open_fee

        bankrupt = False
        if net <= -margin_part + 1e-9:
            # 穿仓：保证金全部亏光
            net = -margin_part
            cash_add = 0.0
            bankrupt = True
        else:
            cash_add = margin_part + net

        acc = self.storage.get_account()
        cash = float(acc.get("cash", 0.0)) + cash_add
        realized = float(acc.get("realized_pnl", 0.0)) + net
        self.storage.set_account(cash, realized_pnl=realized)

        record = TradeRecord(
            symbol=symbol, side=pos.side, qty=close_qty, leverage=pos.leverage,
            entry_price=pos.avg_price, exit_price=exit_price,
            margin=margin_part, fee=fee + open_fee, pnl=net,
            pnl_pct=net / margin_part * 100 if margin_part > 0 else 0.0,
            liq_price=risk.liq_price(pos.side, pos.avg_price, pos.leverage),
            opened_at=pos.opened_at, closed_at=now_text(),
            close_reason=reason, bankrupt=bankrupt,
        )
        self.storage.add_history(record)

        if ratio >= 1.0 - 1e-9:
            self.storage.delete_position(symbol)
        else:
            pos.qty -= close_qty
            pos.margin -= margin_part
            self.storage.save_position(pos)

        log.info("平仓 %s %s %s %g @ %.4f pnl=%.2f", symbol, pos.side, reason,
                 close_qty, exit_price, net)
        return record

    # ---------------- 修改止盈止损 ----------------
    def set_tpsl(self, symbol: str, tp_text: str, sl_text: str) -> dict:
        pos = self.positions().get(symbol)
        if not pos:
            raise ValueError("当前没有该标的的持仓")
        tp = _level(tp_text, pos.avg_price, pos.side, "tp")
        sl = _level(sl_text, pos.avg_price, pos.side, "sl")
        self._validate_levels(pos.side, pos.avg_price, tp, sl)
        pos.tp = tp
        pos.sl = sl
        self.storage.save_position(pos)
        return {"tp": tp, "sl": sl}

    # ---------------- 风控（每次报价后调用） ----------------
    def check_risk(self, prices: dict[str, float]) -> list[dict]:
        events: list[dict] = []

        for p in list(self.positions().values()):
            last = float(prices.get(p.symbol, 0) or 0)
            if last <= 0:
                continue

            # 1) 强平优先
            if risk.hit_liquidation(p.side, p.avg_price, p.leverage, last):
                liq = risk.liq_price(p.side, p.avg_price, p.leverage)
                worst = min(liq, last) if p.is_long else max(liq, last)
                rec = self.close_position(p.symbol, last, "强平", exit_override=worst)
                events.append({"type": "liq", "symbol": p.symbol,
                               "price": worst, "record": rec})
                continue

            # 2) 止盈 / 止损（OCO）
            if risk.hit_tp(p.side, p.tp, last):
                rec = self.close_position(p.symbol, last, "止盈")
                events.append({"type": "tp", "symbol": p.symbol,
                               "price": last, "record": rec})
            elif risk.hit_sl(p.side, p.sl, last):
                rec = self.close_position(p.symbol, last, "止损")
                events.append({"type": "sl", "symbol": p.symbol,
                               "price": last, "record": rec})

        return events

    def liquidation_warnings(self, prices: dict[str, float],
                             distance_pct: float | None = None) -> list[dict]:
        limit = (config.强平预警距离 if distance_pct is None else distance_pct) * 100
        out = []
        for p in self.positions().values():
            last = float(prices.get(p.symbol, 0) or 0)
            if last <= 0:
                continue
            d = risk.distance_to_liq(p.side, p.avg_price, p.leverage, last)
            if 0 < d <= limit:
                out.append({"symbol": p.symbol, "distance": d,
                            "liq": risk.liq_price(p.side, p.avg_price, p.leverage)})
        return out

    # ---------------- 重置 ----------------
    def reset_account(self, prices: dict[str, float], initial: float) -> list[TradeRecord]:
        trades = []
        for p in list(self.positions().values()):
            price = float(prices.get(p.symbol, 0) or 0) or p.avg_price
            rec = self.close_position(p.symbol, price, "重置")
            if rec:
                trades.append(rec)
        self.storage.set_account(initial, initial_balance=initial, realized_pnl=0.0)
        # 需求：重置账户后清空历史仓位
        self.storage.clear_history()
        return trades
