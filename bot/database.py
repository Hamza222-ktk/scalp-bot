"""
database.py — SQLite persistence layer for the Scalp Bot.

Tables:
  signals        — every emitted signal
  paper_trades   — paper-trade outcomes
  coin_stats     — per-coin win/loss/PnL aggregates
  scan_sessions  — metadata for each scan cycle
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
from contextlib import asynccontextmanager, contextmanager
from typing import Any, Dict, List, Optional

from bot.config import settings
from bot.utils import get_logger

log = get_logger("database")


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS signals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol          TEXT    NOT NULL,
    exchange        TEXT    NOT NULL,
    direction       TEXT    NOT NULL DEFAULT 'LONG',
    entry_low       REAL    NOT NULL,
    entry_high      REAL    NOT NULL,
    tp1             REAL    NOT NULL,
    tp2             REAL    NOT NULL,
    stop_loss       REAL    NOT NULL,
    confidence      REAL    NOT NULL,
    risk_level      TEXT    NOT NULL,
    timeframe       TEXT    NOT NULL,
    confirmations   TEXT    NOT NULL,   -- JSON array
    atr_pct         REAL,
    rvol            REAL,
    rsi             REAL,
    whale_detected  INTEGER DEFAULT 0,
    bull_flag       INTEGER DEFAULT 0,
    score_breakdown TEXT,               -- JSON object
    sent_at         REAL    NOT NULL,   -- UNIX timestamp
    outcome         TEXT    DEFAULT 'OPEN'  -- OPEN / TP1 / TP2 / SL / EXPIRED
);

CREATE TABLE IF NOT EXISTS paper_trades (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_id   INTEGER REFERENCES signals(id),
    entry_price REAL    NOT NULL,
    exit_price  REAL,
    pnl_pct     REAL,
    tp1_hit     INTEGER DEFAULT 0,
    tp2_hit     INTEGER DEFAULT 0,
    sl_hit      INTEGER DEFAULT 0,
    opened_at   REAL    NOT NULL,
    closed_at   REAL,
    status      TEXT    DEFAULT 'OPEN'
);

CREATE TABLE IF NOT EXISTS coin_stats (
    symbol      TEXT PRIMARY KEY,
    signals     INTEGER DEFAULT 0,
    wins        INTEGER DEFAULT 0,
    losses      INTEGER DEFAULT 0,
    total_pnl   REAL    DEFAULT 0.0,
    best_pnl    REAL    DEFAULT 0.0,
    worst_pnl   REAL    DEFAULT 0.0,
    avg_conf    REAL    DEFAULT 0.0,
    last_signal REAL    DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS scan_sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange        TEXT,
    coins_scanned   INTEGER DEFAULT 0,
    signals_found   INTEGER DEFAULT 0,
    started_at      REAL    NOT NULL,
    finished_at     REAL,
    btc_bullish     INTEGER DEFAULT 1,
    btc_atr_pct     REAL    DEFAULT 0.0
);

CREATE INDEX IF NOT EXISTS idx_signals_symbol   ON signals(symbol);
CREATE INDEX IF NOT EXISTS idx_signals_sent_at  ON signals(sent_at);
CREATE INDEX IF NOT EXISTS idx_signals_outcome  ON signals(outcome);
"""


# ---------------------------------------------------------------------------
# Database manager
# ---------------------------------------------------------------------------

class Database:
    """Async-friendly wrapper around a synchronous SQLite connection."""

    def __init__(self, db_path: str = settings.db_path) -> None:
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None
        self._lock = asyncio.Lock()

    # ── Lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        """Open the database and initialise schema."""
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        log.info(f"Database opened: {self.db_path}")

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            log.info("Database closed")

    # ── Context manager (sync) ────────────────────────────────────────────

    @contextmanager
    def _cursor(self):
        if not self._conn:
            self.connect()
        cur = self._conn.cursor()  # type: ignore[union-attr]
        try:
            yield cur
            self._conn.commit()    # type: ignore[union-attr]
        except Exception:
            self._conn.rollback()  # type: ignore[union-attr]
            raise
        finally:
            cur.close()

    # ── Signal operations ─────────────────────────────────────────────────

    async def save_signal(self, signal_data: Dict[str, Any]) -> int:
        """Insert a new signal record and return its row ID."""
        async with self._lock:
            with self._cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO signals (
                        symbol, exchange, direction, entry_low, entry_high,
                        tp1, tp2, stop_loss, confidence, risk_level,
                        timeframe, confirmations, atr_pct, rvol, rsi,
                        whale_detected, bull_flag, score_breakdown, sent_at
                    ) VALUES (
                        :symbol, :exchange, :direction, :entry_low, :entry_high,
                        :tp1, :tp2, :stop_loss, :confidence, :risk_level,
                        :timeframe, :confirmations, :atr_pct, :rvol, :rsi,
                        :whale_detected, :bull_flag, :score_breakdown, :sent_at
                    )
                    """,
                    {
                        **signal_data,
                        "confirmations":   json.dumps(signal_data.get("confirmations", [])),
                        "score_breakdown": json.dumps(signal_data.get("score_breakdown", {})),
                    }
                )
                row_id = cur.lastrowid or 0

            # Update coin_stats
            with self._cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO coin_stats (symbol, signals, avg_conf, last_signal)
                    VALUES (:symbol, 1, :conf, :ts)
                    ON CONFLICT(symbol) DO UPDATE SET
                        signals    = signals + 1,
                        avg_conf   = (avg_conf * signals + :conf) / (signals + 1),
                        last_signal = :ts
                    """,
                    {
                        "symbol": signal_data["symbol"],
                        "conf":   signal_data["confidence"],
                        "ts":     signal_data.get("sent_at", time.time()),
                    }
                )

            log.debug(f"Saved signal id={row_id} for {signal_data['symbol']}")
            return row_id

    async def update_signal_outcome(
        self,
        signal_id: int,
        outcome: str,          # TP1 / TP2 / SL / EXPIRED
    ) -> None:
        async with self._lock:
            with self._cursor() as cur:
                cur.execute(
                    "UPDATE signals SET outcome=? WHERE id=?",
                    (outcome, signal_id)
                )

    # ── Paper-trade operations ────────────────────────────────────────────

    async def open_paper_trade(self, signal_id: int, entry_price: float) -> int:
        async with self._lock:
            with self._cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO paper_trades (signal_id, entry_price, opened_at)
                    VALUES (?, ?, ?)
                    """,
                    (signal_id, entry_price, time.time())
                )
                return cur.lastrowid or 0

    async def close_paper_trade(
        self,
        trade_id: int,
        exit_price: float,
        pnl_pct: float,
        tp1_hit: bool,
        tp2_hit: bool,
        sl_hit:  bool,
    ) -> None:
        status = "TP2" if tp2_hit else ("TP1" if tp1_hit else ("SL" if sl_hit else "CLOSED"))
        async with self._lock:
            with self._cursor() as cur:
                cur.execute(
                    """
                    UPDATE paper_trades
                    SET exit_price=?, pnl_pct=?, tp1_hit=?, tp2_hit=?,
                        sl_hit=?, closed_at=?, status=?
                    WHERE id=?
                    """,
                    (
                        exit_price, pnl_pct,
                        int(tp1_hit), int(tp2_hit), int(sl_hit),
                        time.time(), status, trade_id
                    )
                )

            # Update coin_stats wins/losses
            with self._cursor() as cur:
                # Get the symbol
                cur.execute(
                    "SELECT s.symbol FROM signals s "
                    "JOIN paper_trades pt ON pt.signal_id=s.id "
                    "WHERE pt.id=?",
                    (trade_id,)
                )
                row = cur.fetchone()
                if row:
                    symbol = row["symbol"]
                    win  = 1 if tp1_hit or tp2_hit else 0
                    loss = 1 if sl_hit else 0
                    cur.execute(
                        """
                        UPDATE coin_stats SET
                            wins     = wins + ?,
                            losses   = losses + ?,
                            total_pnl= total_pnl + ?,
                            best_pnl = MAX(best_pnl, ?),
                            worst_pnl= MIN(worst_pnl, ?)
                        WHERE symbol=?
                        """,
                        (win, loss, pnl_pct, pnl_pct, pnl_pct, symbol)
                    )

    # ── Statistics queries ────────────────────────────────────────────────

    async def get_stats(self) -> Dict[str, Any]:
        """Return global trading statistics."""
        async with self._lock:
            with self._cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        COUNT(*)                                     AS total_signals,
                        SUM(CASE WHEN outcome='TP2' THEN 1 ELSE 0 END) AS tp2_hits,
                        SUM(CASE WHEN outcome='TP1' THEN 1 ELSE 0 END) AS tp1_hits,
                        SUM(CASE WHEN outcome='SL'  THEN 1 ELSE 0 END) AS sl_hits,
                        AVG(confidence)                              AS avg_confidence
                    FROM signals
                    """
                )
                row = cur.fetchone()
                total  = row["total_signals"] or 0
                tp2    = row["tp2_hits"] or 0
                tp1    = row["tp1_hits"] or 0
                sl     = row["sl_hits"] or 0
                closed = tp2 + tp1 + sl
                win_rate = (tp2 + tp1) / closed * 100 if closed > 0 else 0.0

                cur.execute(
                    "SELECT SUM(pnl_pct) AS total_pnl FROM paper_trades"
                )
                pnl_row = cur.fetchone()
                total_pnl = pnl_row["total_pnl"] or 0.0

            return {
                "total_signals":  total,
                "closed_trades":  closed,
                "tp2_hits":       tp2,
                "tp1_hits":       tp1,
                "sl_hits":        sl,
                "win_rate":       round(win_rate, 1),
                "total_pnl":      round(total_pnl, 2),
                "avg_confidence": round(row["avg_confidence"] or 0.0, 1),
            }

    async def get_top_coins(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Return top-performing coins by win-rate."""
        async with self._lock:
            with self._cursor() as cur:
                cur.execute(
                    """
                    SELECT *,
                           CASE WHEN (wins+losses)>0
                                THEN CAST(wins AS REAL)/(wins+losses)*100
                                ELSE 0 END AS win_rate
                    FROM coin_stats
                    WHERE signals >= 2
                    ORDER BY win_rate DESC, total_pnl DESC
                    LIMIT ?
                    """,
                    (limit,)
                )
                return [dict(r) for r in cur.fetchall()]

    async def get_recent_signals(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Return the most recent signals."""
        async with self._lock:
            with self._cursor() as cur:
                cur.execute(
                    """
                    SELECT * FROM signals
                    ORDER BY sent_at DESC
                    LIMIT ?
                    """,
                    (limit,)
                )
                rows = cur.fetchall()
                result = []
                for r in rows:
                    d = dict(r)
                    try:
                        d["confirmations"]   = json.loads(d["confirmations"])
                        d["score_breakdown"] = json.loads(d["score_breakdown"] or "{}")
                    except (json.JSONDecodeError, TypeError):
                        pass
                    result.append(d)
                return result

    # ── Scan session ──────────────────────────────────────────────────────

    async def start_scan_session(
        self,
        exchange: str,
        btc_bullish: bool,
        btc_atr_pct: float,
    ) -> int:
        async with self._lock:
            with self._cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO scan_sessions (exchange, started_at, btc_bullish, btc_atr_pct)
                    VALUES (?, ?, ?, ?)
                    """,
                    (exchange, time.time(), int(btc_bullish), btc_atr_pct)
                )
                return cur.lastrowid or 0

    async def finish_scan_session(
        self,
        session_id: int,
        coins_scanned: int,
        signals_found: int,
    ) -> None:
        async with self._lock:
            with self._cursor() as cur:
                cur.execute(
                    """
                    UPDATE scan_sessions
                    SET finished_at=?, coins_scanned=?, signals_found=?
                    WHERE id=?
                    """,
                    (time.time(), coins_scanned, signals_found, session_id)
                )


# Singleton
db = Database()
