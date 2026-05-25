"""
websocket_manager.py — Real-time WebSocket candle streaming.

Streams live 1-minute candles from the exchange via CCXT's watch_ohlcv,
maintains a rolling in-memory OHLCV buffer per symbol, and triggers
callbacks when a new candle closes.

Design:
  - One WebSocketManager per exchange session
  - Symbols can be subscribed / unsubscribed dynamically
  - Auto-reconnect on connection loss
  - Graceful shutdown
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Callable, Deque, Dict, List, Optional

import pandas as pd

from bot.config import settings
from bot.indicators import Col
from bot.utils import get_logger

log = get_logger("websocket_manager")

# Type alias: async callback(symbol, df) called on each closed candle
CandleCallback = Callable[[str, pd.DataFrame], None]


# ---------------------------------------------------------------------------
# Rolling candle buffer
# ---------------------------------------------------------------------------

class CandleBuffer:
    """
    A fixed-size deque of OHLCV rows for a single (symbol, timeframe) pair.
    Converts raw CCXT ohlcv lists [ [ts, o, h, l, c, v], ... ] to a DataFrame.
    """

    MAX_SIZE = 500

    def __init__(self, symbol: str, timeframe: str) -> None:
        self.symbol    = symbol
        self.timeframe = timeframe
        self._rows: Deque[list] = deque(maxlen=self.MAX_SIZE)
        self._last_ts: int = 0  # ms timestamp of last closed candle

    def update(self, candles: List[list]) -> Optional[pd.DataFrame]:
        """
        Push new candles into the buffer.
        Returns a DataFrame if at least one *new closed* candle was added,
        else None.
        """
        if not candles:
            return None

        new_closed = False
        for row in candles:
            ts = int(row[0])
            if ts > self._last_ts:
                self._rows.append(row)
                if ts != int(candles[-1][0]):  # not the live (incomplete) candle
                    self._last_ts = ts
                    new_closed = True

        if not new_closed and self._rows:
            # Still return current df so callers can update live price
            pass

        return self.to_dataframe() if self._rows else None

    def to_dataframe(self) -> pd.DataFrame:
        data = list(self._rows)
        df = pd.DataFrame(
            data,
            columns=["timestamp", Col.OPEN, Col.HIGH, Col.LOW, Col.CLOSE, Col.VOLUME],
        )
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df.set_index("timestamp", inplace=True)
        return df.astype(float)

    def has_enough_data(self, min_rows: int = 60) -> bool:
        return len(self._rows) >= min_rows


# ---------------------------------------------------------------------------
# WebSocket manager
# ---------------------------------------------------------------------------

class WebSocketManager:
    """
    Manages WebSocket subscriptions for multiple symbols on one exchange.
    Runs a background asyncio task per subscribed symbol.
    """

    def __init__(self) -> None:
        self._exchange: Optional[object]   = None
        self._tasks:    Dict[str, asyncio.Task] = {}
        self._buffers:  Dict[str, CandleBuffer] = {}
        self._callbacks: List[CandleCallback]   = []
        self._running = False

    # ── Public API ────────────────────────────────────────────────────────

    def set_exchange(self, exchange) -> None:
        """Attach a ccxt.async_support.Exchange instance (must support WS)."""
        self._exchange = exchange

    def add_callback(self, cb: CandleCallback) -> None:
        """Register a coroutine callback(symbol, df) for candle events."""
        self._callbacks.append(cb)

    async def subscribe(self, symbol: str, timeframe: str = settings.tf_entry) -> None:
        """Start streaming candles for `symbol`."""
        key = f"{symbol}:{timeframe}"
        if key in self._tasks and not self._tasks[key].done():
            return  # Already subscribed

        self._buffers[key] = CandleBuffer(symbol, timeframe)
        task = asyncio.create_task(
            self._stream(symbol, timeframe),
            name=f"ws_{symbol}_{timeframe}",
        )
        self._tasks[key] = task
        log.info(f"Subscribed WebSocket: {symbol} @ {timeframe}")

    async def unsubscribe(self, symbol: str, timeframe: str = settings.tf_entry) -> None:
        """Stop streaming candles for `symbol`."""
        key = f"{symbol}:{timeframe}"
        task = self._tasks.pop(key, None)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._buffers.pop(key, None)
        log.info(f"Unsubscribed WebSocket: {symbol} @ {timeframe}")

    async def start(self) -> None:
        self._running = True
        log.info("WebSocketManager started")

    async def stop(self) -> None:
        self._running = False
        for task in list(self._tasks.values()):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()
        self._buffers.clear()
        log.info("WebSocketManager stopped")

    def get_buffer(self, symbol: str, timeframe: str = settings.tf_entry) -> Optional[CandleBuffer]:
        return self._buffers.get(f"{symbol}:{timeframe}")

    # ── Streaming coroutine ───────────────────────────────────────────────

    async def _stream(self, symbol: str, timeframe: str) -> None:
        """Long-running task: watch OHLCV and dispatch candle events."""
        key = f"{symbol}:{timeframe}"
        reconnect_delay = settings.ws_reconnect_delay

        while self._running:
            try:
                if self._exchange is None:
                    await asyncio.sleep(1)
                    continue

                # Some exchanges require market loading first
                candles = await self._exchange.watch_ohlcv(symbol, timeframe)  # type: ignore

                buf = self._buffers.get(key)
                if buf is None:
                    break

                df = buf.update(candles)
                if df is not None and buf.has_enough_data():
                    await self._dispatch(symbol, df)

                reconnect_delay = settings.ws_reconnect_delay  # reset on success

            except asyncio.CancelledError:
                log.debug(f"WS stream cancelled: {key}")
                break
            except Exception as exc:
                log.warning(
                    f"WS stream error ({key}): {exc} — "
                    f"reconnecting in {reconnect_delay}s"
                )
                await asyncio.sleep(reconnect_delay)
                reconnect_delay = min(reconnect_delay * 2, 60)  # exponential back-off

    async def _dispatch(self, symbol: str, df: pd.DataFrame) -> None:
        """Invoke all registered callbacks with (symbol, df)."""
        for cb in self._callbacks:
            try:
                if asyncio.iscoroutinefunction(cb):
                    await cb(symbol, df)
                else:
                    cb(symbol, df)
            except Exception as exc:
                log.error(f"Candle callback error ({symbol}): {exc}")


# Singleton
ws_manager = WebSocketManager()
