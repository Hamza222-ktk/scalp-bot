"""
scanner.py — Real-time market scanner for the Scalp Bot.

Responsibilities:
  1. Fetch and rank top-N USDT pairs by 24 h volume
  2. Update BTC market condition (trend, ATR, RSI)
  3. For each candidate coin, fetch OHLCV for 1m / 5m / 15m
  4. Delegate to strategies.evaluate_symbol()
  5. Enforce active-signal cap and cooldown
  6. Persist signals to database
  7. Return ScalpSignal objects to the caller (telegram_bot.py)

The scanner runs in a continuous asyncio loop with SCAN_INTERVAL sleeping.
"""

from __future__ import annotations

import asyncio
import time
from typing import Dict, List, Optional, Set

import ccxt.async_support as ccxt
import pandas as pd

from bot.config import settings
from bot.database import db
from bot.indicators import Col, add_all_indicators, get_atr_pct
from bot.strategies import PaperTrade, ScalpSignal, btc_cond, evaluate_symbol
from bot.utils import cooldown, get_logger, is_spread_acceptable

log = get_logger("scanner")


# ---------------------------------------------------------------------------
# Exchange factory
# ---------------------------------------------------------------------------

EXCHANGE_CLASSES: Dict[str, type] = {
    "binance": ccxt.binance,
    "bybit":   ccxt.bybit,
    "kucoin":  ccxt.kucoin,
    "bingx":   ccxt.bingx,
    "okx":     ccxt.okx,
}


def build_exchange(exchange_id: str) -> ccxt.Exchange:
    """Instantiate a CCXT exchange with sensible defaults for spot scanning."""
    cls = EXCHANGE_CLASSES.get(exchange_id.lower())
    if cls is None:
        raise ValueError(f"Unsupported exchange: {exchange_id}. "
                         f"Choose from: {list(EXCHANGE_CLASSES.keys())}")

    params: Dict = {
        "enableRateLimit": True,
        "options": {"defaultType": "spot"},
    }
    if settings.api_key:
        params["apiKey"] = settings.api_key
    if settings.api_secret:
        params["secret"] = settings.api_secret

    exchange = cls(params)
    return exchange


# ---------------------------------------------------------------------------
# OHLCV helper
# ---------------------------------------------------------------------------

async def fetch_ohlcv(
    exchange: ccxt.Exchange,
    symbol: str,
    timeframe: str,
    limit: int = 300,
) -> Optional[pd.DataFrame]:
    """Fetch OHLCV candles and return as a DataFrame."""
    try:
        raw = await exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        if not raw or len(raw) < 50:
            return None
        df = pd.DataFrame(raw, columns=["timestamp", Col.OPEN, Col.HIGH, Col.LOW, Col.CLOSE, Col.VOLUME])
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df.set_index("timestamp", inplace=True)
        df = df.astype(float)
        return df
    except Exception as exc:
        log.debug(f"fetch_ohlcv({symbol}, {timeframe}) failed: {exc}")
        return None


# ---------------------------------------------------------------------------
# BTC condition updater
# ---------------------------------------------------------------------------

async def update_btc_condition(exchange: ccxt.Exchange) -> None:
    """
    Update the global btc_cond singleton with the latest BTC/USDT data.
    Called once per scan cycle before scanning altcoins.
    """
    df = await fetch_ohlcv(exchange, "BTC/USDT", settings.tf_main, limit=250)
    if df is None:
        log.warning("Could not fetch BTC/USDT data — assuming neutral condition")
        btc_cond.is_bullish  = True
        btc_cond.atr_pct     = 0.0
        btc_cond.trend_score = 0.5
        return

    df = add_all_indicators(df)
    row = df.iloc[-1]

    price  = float(row[Col.CLOSE])
    ema20  = float(row.get(Col.EMA20,  price))
    ema50  = float(row.get(Col.EMA50,  price))
    ema200 = float(row.get(Col.EMA200, price))
    rsi    = float(row.get(Col.RSI,    50.0))

    btc_cond.atr_pct    = float(row.get(Col.ATR_PCT, 0.0))
    btc_cond.rsi        = rsi
    btc_cond.is_bullish = (price > ema200 and ema20 > ema50)

    # Normalised trend score 0–1
    checks = [
        price > ema200,
        ema20 > ema50,
        rsi > 45,
        rsi < 65,
    ]
    btc_cond.trend_score = sum(checks) / len(checks)

    log.info(
        f"BTC condition — bullish={btc_cond.is_bullish} "
        f"ATR%={btc_cond.atr_pct:.2f} RSI={btc_cond.rsi:.1f} "
        f"score={btc_cond.trend_score:.2f}"
    )


# ---------------------------------------------------------------------------
# Top-coin picker
# ---------------------------------------------------------------------------

async def get_top_usdt_pairs(
    exchange: ccxt.Exchange,
    limit: int = settings.top_coins_limit,
) -> List[str]:
    """
    Return the top `limit` USDT-quoted spot pairs sorted by 24h USD volume,
    applying a minimum volume filter and excluding stablecoins.
    """
    STABLECOINS = {"USDC", "BUSD", "TUSD", "DAI", "FDUSD", "USDD", "USDP"}
    try:
        tickers = await exchange.fetch_tickers()
    except Exception as exc:
        log.error(f"fetch_tickers failed: {exc}")
        return []

    pairs: List[tuple] = []
    for symbol, ticker in tickers.items():
        if not symbol.endswith(f"/{settings.quote_currency}"):
            continue
        base = symbol.split("/")[0]
        if base in STABLECOINS or base == "BTC":
            continue
        vol_usd = float(ticker.get("quoteVolume") or 0)
        if vol_usd < settings.min_volume_usd:
            continue
        pairs.append((symbol, vol_usd))

    pairs.sort(key=lambda x: x[1], reverse=True)
    result = [p[0] for p in pairs[:limit]]
    log.info(f"Top USDT pairs selected: {len(result)} / {len(pairs)} candidates")
    return result


# ---------------------------------------------------------------------------
# Single-coin evaluator
# ---------------------------------------------------------------------------

async def scan_single_coin(
    exchange: ccxt.Exchange,
    symbol: str,
) -> Optional[ScalpSignal]:
    """
    Fetch multi-timeframe data for `symbol` and evaluate it.
    Returns a ScalpSignal or None.
    """
    # Cooldown check
    if not cooldown.can_signal(symbol):
        remaining = cooldown.time_until_ready(symbol)
        log.debug(f"{symbol}: Cooldown active ({remaining:.0f}s remaining)")
        return None

    # Parallel OHLCV fetch for all three timeframes
    df_1m, df_5m, df_15m = await asyncio.gather(
        fetch_ohlcv(exchange, symbol, settings.tf_entry,   limit=200),
        fetch_ohlcv(exchange, symbol, settings.tf_main,    limit=300),
        fetch_ohlcv(exchange, symbol, settings.tf_confirm, limit=300),
        return_exceptions=False,
    )

    if df_5m is None or len(df_5m) < 60:
        return None

    # Optional spread check using orderbook
    try:
        ob = await exchange.fetch_order_book(symbol, limit=5)
        bids = ob.get("bids", [])
        asks = ob.get("asks", [])
        if bids and asks:
            if not is_spread_acceptable(bids[0][0], asks[0][0]):
                log.debug(f"{symbol}: Spread too wide, skipping")
                return None
    except Exception:
        pass  # Spread check is best-effort

    return evaluate_symbol(
        symbol   = symbol,
        exchange = exchange.id,
        df_1m    = df_1m if df_1m is not None else df_5m,
        df_5m    = df_5m,
        df_15m   = df_15m if df_15m is not None else df_5m,
    )


# ---------------------------------------------------------------------------
# Main scanner loop
# ---------------------------------------------------------------------------

class Scanner:
    """
    Continuously scans the market and yields signals via `signal_callback`.
    Also manages paper-trade updates.
    """

    def __init__(self, signal_callback) -> None:
        """
        Parameters
        ----------
        signal_callback : async callable(ScalpSignal)
            Called for every qualifying signal.
        """
        self.signal_callback = signal_callback
        self.exchange: Optional[ccxt.Exchange] = None
        self._active_signals: Dict[str, ScalpSignal] = {}
        self._paper_trades:   Dict[str, PaperTrade]  = {}
        self._running = False

    # ── Lifecycle ─────────────────────────────────────────────────────────

    async def start(self) -> None:
        log.info(f"Starting scanner on {settings.exchange_id.upper()}")
        self.exchange = build_exchange(settings.exchange_id)
        db.connect()
        self._running = True
        await self._loop()

    async def stop(self) -> None:
        self._running = False
        if self.exchange:
            await self.exchange.close()
        db.close()
        log.info("Scanner stopped")

    # ── Main loop ─────────────────────────────────────────────────────────

    async def _loop(self) -> None:
        while self._running:
            try:
                await self._scan_cycle()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.exception(f"Scan cycle error: {exc}")

            log.info(f"Sleeping {settings.scan_interval}s until next scan…")
            await asyncio.sleep(settings.scan_interval)

    async def _scan_cycle(self) -> None:
        """One full scan cycle."""
        start = time.time()
        assert self.exchange is not None

        # 1. Update BTC condition
        await update_btc_condition(self.exchange)

        # 2. Update paper trades with latest prices
        await self._update_paper_trades()

        # 3. Active-signal cap check
        if len(self._active_signals) >= settings.max_active_signals:
            log.info(
                f"Max active signals reached ({settings.max_active_signals}), "
                "skipping scan"
            )
            return

        # 4. Get top coins
        pairs = await get_top_usdt_pairs(self.exchange)
        if not pairs:
            log.warning("No pairs returned by top-coin picker")
            return

        session_id = await db.start_scan_session(
            exchange    = self.exchange.id,
            btc_bullish = btc_cond.is_bullish,
            btc_atr_pct = btc_cond.atr_pct,
        )

        signals_found = 0

        # 5. Scan each coin (with concurrency limit to avoid rate limiting)
        semaphore = asyncio.Semaphore(5)

        async def _guarded_scan(sym: str) -> Optional[ScalpSignal]:
            async with semaphore:
                return await scan_single_coin(self.exchange, sym)  # type: ignore

        tasks = [_guarded_scan(sym) for sym in pairs]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        for signal in results:
            if isinstance(signal, ScalpSignal):
                # Double-check active cap after gathering
                if len(self._active_signals) >= settings.max_active_signals:
                    break
                if signal.symbol in self._active_signals:
                    continue

                await self._process_signal(signal)
                signals_found += 1

        elapsed = time.time() - start
        log.info(
            f"Scan complete — {len(pairs)} coins scanned, "
            f"{signals_found} signals found in {elapsed:.1f}s"
        )

        await db.finish_scan_session(
            session_id    = session_id,
            coins_scanned = len(pairs),
            signals_found = signals_found,
        )

    # ── Signal processing ─────────────────────────────────────────────────

    async def _process_signal(self, signal: ScalpSignal) -> None:
        """Persist signal, start paper trade, register cooldown, notify."""
        signal_data = {
            "symbol":        signal.symbol,
            "exchange":      signal.exchange,
            "direction":     signal.direction,
            "entry_low":     signal.entry_low,
            "entry_high":    signal.entry_high,
            "tp1":           signal.tp1,
            "tp2":           signal.tp2,
            "stop_loss":     signal.stop_loss,
            "confidence":    signal.confidence,
            "risk_level":    signal.risk_level,
            "timeframe":     signal.timeframe,
            "confirmations": signal.confirmations,
            "atr_pct":       signal.atr_pct,
            "rvol":          signal.rvol,
            "rsi":           signal.rsi,
            "whale_detected":int(signal.whale_detected),
            "bull_flag":     int(signal.bull_flag),
            "score_breakdown": signal.score_breakdown,
            "sent_at":       signal.timestamp,
        }
        signal_id = await db.save_signal(signal_data)

        if settings.paper_trading:
            entry = (signal.entry_low + signal.entry_high) / 2
            trade_id = await db.open_paper_trade(signal_id, entry)
            paper = PaperTrade(signal)
            self._paper_trades[signal.symbol] = paper
            log.info(f"Paper trade opened for {signal.symbol} (id={trade_id})")

        self._active_signals[signal.symbol] = signal
        cooldown.record_signal(signal.symbol)

        log.info(
            f"🚀 Signal: {signal.symbol} | Confidence={signal.confidence}% | "
            f"Entry={signal.entry_low:.4f}-{signal.entry_high:.4f}"
        )

        # Notify Telegram
        await self.signal_callback(signal)

    # ── Paper-trade updater ───────────────────────────────────────────────

    async def _update_paper_trades(self) -> None:
        """Check open paper trades against current price."""
        if not self._paper_trades or self.exchange is None:
            return

        closed: List[str] = []

        for symbol, trade in list(self._paper_trades.items()):
            if trade.closed:
                closed.append(symbol)
                continue
            try:
                ticker = await self.exchange.fetch_ticker(symbol)
                price  = float(ticker.get("last") or 0)
                if price <= 0:
                    continue

                was_closed = trade.closed
                trade.update(price)

                if trade.closed and not was_closed:
                    outcome = "TP2" if trade.tp2_hit else ("SL" if trade.sl_hit else "TP1")
                    log.info(
                        f"Paper trade closed: {symbol} — {outcome} "
                        f"PnL={trade.pnl_pct:.2f}%"
                    )
                    if trade.sl_hit:
                        cooldown.record_failed(symbol)
                    closed.append(symbol)

            except Exception as exc:
                log.debug(f"Paper trade update error ({symbol}): {exc}")

        for sym in closed:
            self._paper_trades.pop(sym, None)
            self._active_signals.pop(sym, None)

    # ── Properties ────────────────────────────────────────────────────────

    @property
    def active_signal_count(self) -> int:
        return len(self._active_signals)

    @property
    def active_signals(self) -> Dict[str, ScalpSignal]:
        return dict(self._active_signals)
