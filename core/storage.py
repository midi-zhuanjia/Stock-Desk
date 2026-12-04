# -*- coding: utf-8 -*-
"""SQLite 持久化：自选、账户、持仓、历史仓位、提醒记录"""
import sqlite3
import threading
from pathlib import Path

from core.models import Position, TradeRecord, now_text


class Storage:
    def __init__(self, db_path: Path, 初始资金: float):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self._create_tables()
        self._ensure_account(初始资金)

    # ---------------- 建表 ----------------
    def _create_tables(self):
        c = self.conn
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS watchlist(
                symbol TEXT PRIMARY KEY,
                sort   INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS account(
                id              INTEGER PRIMARY KEY CHECK (id = 1),
                cash            REAL NOT NULL,
                initial_balance REAL NOT NULL,
                realized_pnl    REAL NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS positions(
                symbol     TEXT PRIMARY KEY,
                side       TEXT NOT NULL,
                qty        REAL NOT NULL,
                avg_price  REAL NOT NULL,
                leverage   REAL NOT NULL,
                margin     REAL NOT NULL,
                tp         REAL,
                sl         REAL,
                opened_at  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS history(
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol       TEXT NOT NULL,
                side         TEXT NOT NULL,
                qty          REAL NOT NULL,
                leverage     REAL NOT NULL,
                entry_price  REAL NOT NULL,
                exit_price   REAL NOT NULL,
                margin       REAL NOT NULL,
                fee          REAL NOT NULL,
                pnl          REAL NOT NULL,
                pnl_pct      REAL NOT NULL,
                liq_price    REAL NOT NULL,
                opened_at    TEXT NOT NULL,
                closed_at    TEXT NOT NULL,
                close_reason TEXT NOT NULL,
                bankrupt     INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS alerts(
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                ts      TEXT NOT NULL,
                symbol  TEXT NOT NULL,
                kind    TEXT NOT NULL,
                message TEXT NOT NULL
            );
            """
        )
        c.commit()

    def _ensure_account(self, 初始资金: float):
        with self._lock:
            row = self.conn.execute("SELECT id FROM account WHERE id = 1").fetchone()
            if row is None:
                self.conn.execute(
                    "INSERT INTO account(id, cash, initial_balance, realized_pnl) VALUES (1, ?, ?, 0)",
                    (初始资金, 初始资金),
                )
                self.conn.commit()

    # ---------------- 自选 ----------------
    def get_watchlist(self) -> list[str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT symbol FROM watchlist ORDER BY sort ASC, symbol ASC"
            ).fetchall()
        return [r["symbol"] for r in rows]

    def set_watchlist(self, symbols: list[str]):
        with self._lock:
            self.conn.execute("DELETE FROM watchlist")
            self.conn.executemany(
                "INSERT INTO watchlist(symbol, sort) VALUES (?, ?)",
                [(s, i) for i, s in enumerate(symbols)],
            )
            self.conn.commit()

    def add_symbol(self, symbol: str) -> bool:
        symbol = symbol.upper().strip()
        with self._lock:
            exist = self.conn.execute(
                "SELECT 1 FROM watchlist WHERE symbol = ?", (symbol,)
            ).fetchone()
            if exist:
                return False
            n = self.conn.execute("SELECT COUNT(*) FROM watchlist").fetchone()[0]
            self.conn.execute(
                "INSERT INTO watchlist(symbol, sort) VALUES (?, ?)", (symbol, n)
            )
            self.conn.commit()
        return True

    def remove_symbol(self, symbol: str):
        with self._lock:
            self.conn.execute("DELETE FROM watchlist WHERE symbol = ?", (symbol,))
            self.conn.commit()

    def move_symbol(self, symbol: str, delta: int):
        symbols = self.get_watchlist()
        if symbol not in symbols:
            return
        i = symbols.index(symbol)
        j = max(0, min(len(symbols) - 1, i + delta))
        if i == j:
            return
        symbols.insert(j, symbols.pop(i))
        self.set_watchlist(symbols)

    # ---------------- 账户 ----------------
    def get_account(self) -> dict:
        with self._lock:
            row = self.conn.execute("SELECT * FROM account WHERE id = 1").fetchone()
        return dict(row) if row else {}

    def set_account(self, cash: float, initial_balance: float | None = None,
                    realized_pnl: float | None = None):
        acc = self.get_account()
        ib = acc.get("initial_balance", cash) if initial_balance is None else initial_balance
        rp = acc.get("realized_pnl", 0.0) if realized_pnl is None else realized_pnl
        with self._lock:
            self.conn.execute(
                "UPDATE account SET cash=?, initial_balance=?, realized_pnl=? WHERE id=1",
                (cash, ib, rp),
            )
            self.conn.commit()

    # ---------------- 持仓 ----------------
    def get_positions(self) -> dict[str, Position]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM positions").fetchall()
        out: dict[str, Position] = {}
        for r in rows:
            p = Position(
                symbol=r["symbol"], side=r["side"], qty=r["qty"],
                avg_price=r["avg_price"], leverage=r["leverage"],
                margin=r["margin"], tp=r["tp"], sl=r["sl"], opened_at=r["opened_at"],
            )
            out[p.symbol] = p
        return out

    def save_position(self, p: Position):
        with self._lock:
            self.conn.execute(
                """INSERT INTO positions(symbol, side, qty, avg_price, leverage, margin, tp, sl, opened_at)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(symbol) DO UPDATE SET
                     side=excluded.side, qty=excluded.qty, avg_price=excluded.avg_price,
                     leverage=excluded.leverage, margin=excluded.margin,
                     tp=excluded.tp, sl=excluded.sl, opened_at=excluded.opened_at""",
                (p.symbol, p.side, p.qty, p.avg_price, p.leverage, p.margin,
                 p.tp, p.sl, p.opened_at),
            )
            self.conn.commit()

    def delete_position(self, symbol: str):
        with self._lock:
            self.conn.execute("DELETE FROM positions WHERE symbol = ?", (symbol,))
            self.conn.commit()

    # ---------------- 历史仓位 ----------------
    def add_history(self, t: TradeRecord):
        with self._lock:
            self.conn.execute(
                """INSERT INTO history(symbol, side, qty, leverage, entry_price, exit_price,
                       margin, fee, pnl, pnl_pct, liq_price, opened_at, closed_at,
                       close_reason, bankrupt)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (t.symbol, t.side, t.qty, t.leverage, t.entry_price, t.exit_price,
                 t.margin, t.fee, t.pnl, t.pnl_pct, t.liq_price, t.opened_at,
                 t.closed_at, t.close_reason, int(t.bankrupt)),
            )
            self.conn.commit()

    def list_history(self, symbol: str | None = None,
                     reason: str | None = None, limit: int = 5000) -> list[dict]:
        sql = "SELECT * FROM history WHERE 1=1"
        args: list = []
        if symbol:
            sql += " AND symbol = ?"
            args.append(symbol)
        if reason:
            sql += " AND close_reason = ?"
            args.append(reason)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self.conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def clear_history(self):
        with self._lock:
            self.conn.execute("DELETE FROM history")
            self.conn.commit()

    # ---------------- 提醒记录 ----------------
    def add_alert(self, symbol: str, kind: str, message: str):
        with self._lock:
            self.conn.execute(
                "INSERT INTO alerts(ts, symbol, kind, message) VALUES (?,?,?,?)",
                (now_text(), symbol, kind, message),
            )
            self.conn.commit()

    def close(self):
        with self._lock:
            self.conn.close()
