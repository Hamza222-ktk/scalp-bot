"""
utils.py — Shared utility helpers for the Scalp Bot.

Includes:
  - Logging factory
  - Price / percentage formatters
  - Cooldown tracker
  - Retry decorator
  - Market-structure helpers (HH/HL detection)
  - Risk-level classifier
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar

import pandas as pd

from bot.config import settings

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

_loggers: Dict[str, logging.Logger] = {}


def get_logger(name: str) -> logging.Logger:
    """Return a named logger, creating it if needed."""
    if name in _loggers:
        return _loggers[name]

    os.makedirs(settings.log_dir, exist_ok=True)

    logger = logging.getLogger(name)
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    logger.setLevel(level)

    if not logger.handlers:
        fmt = logging.Formatter(
            "%(asctime)s | %(name)-20s | %(levelname)-8s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        # Console handler
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        logger.addHandler(ch)

        # File handler (daily rotation would require RotatingFileHandler but
        # TimedRotatingFileHandler is fine for production)
        from logging.handlers import TimedRotatingFileHandler
        log_file = os.path.join(settings.log_dir, f"{name.replace('.', '_')}.log")
        fh = TimedRotatingFileHandler(log_file, when="midnight", backupCount=7)
        fh.setFormatter(fmt)
        logger.addHandler(fh)

    logger.propagate = False
    _loggers[name] = logger
    return logger


# ---------------------------------------------------------------------------
# Retry decorator (async-safe)
# ---------------------------------------------------------------------------

F = TypeVar("F", bound=Callable[..., Any])


def async_retry(
    max_attempts: int = 3,
    delay: float = 1.0,
    exceptions: Tuple[type, ...] = (Exception,),
) -> Callable[[F], F]:
    """Decorator that retries an async function on specified exceptions."""
    def decorator(func: F) -> F:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            last_exc: Optional[Exception] = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return await func(*args, **kwargs)
                except exceptions as exc:
                    last_exc = exc
                    log = get_logger("utils.retry")
                    log.warning(
                        f"{func.__name__} attempt {attempt}/{max_attempts} "
                        f"failed: {exc}"
                    )
                    if attempt < max_attempts:
                        await asyncio.sleep(delay * attempt)
            raise last_exc  # type: ignore[misc]
        return wrapper  # type: ignore[return-value]
    return decorator


# ---------------------------------------------------------------------------
# Cooldown tracker
# ---------------------------------------------------------------------------

class CooldownTracker:
    """
    Thread/coroutine-safe cooldown registry.
    Tracks per-symbol last signal timestamps and enforces waiting periods.
    """

    def __init__(self) -> None:
        self._last_signal: Dict[str, float] = {}
        self._failed_trade: Dict[str, float] = {}

    def can_signal(self, symbol: str) -> bool:
        now = time.time()
        last = self._last_signal.get(symbol, 0.0)
        failed = self._failed_trade.get(symbol, 0.0)

        if now - failed < settings.failed_trade_cooldown:
            return False
        if now - last < settings.signal_cooldown:
            return False
        return True

    def record_signal(self, symbol: str) -> None:
        self._last_signal[symbol] = time.time()

    def record_failed(self, symbol: str) -> None:
        self._failed_trade[symbol] = time.time()

    def time_until_ready(self, symbol: str) -> float:
        """Returns seconds until symbol is ready; 0 if already ready."""
        now = time.time()
        last = self._last_signal.get(symbol, 0.0)
        failed = self._failed_trade.get(symbol, 0.0)
        remaining_signal = max(0.0, settings.signal_cooldown - (now - last))
        remaining_failed = max(0.0, settings.failed_trade_cooldown - (now - failed))
        return max(remaining_signal, remaining_failed)


# Singleton used across the app
cooldown = CooldownTracker()


# ---------------------------------------------------------------------------
# Price / percentage formatters
# ---------------------------------------------------------------------------

def fmt_price(price: float, decimals: int = 4) -> str:
    """Format a price to a reasonable number of decimal places."""
    if price >= 1000:
        return f"{price:,.2f}"
    if price >= 1:
        return f"{price:.4f}"
    return f"{price:.8f}"


def fmt_pct(value: float) -> str:
    """Format a ratio (e.g. 0.025) as a percentage string '+2.50%'."""
    sign = "+" if value >= 0 else ""
    return f"{sign}{value * 100:.2f}%"


def round_to_tick(price: float, tick: float) -> float:
    """Round price to the nearest tick size."""
    if tick <= 0:
        return price
    return round(round(price / tick) * tick, 10)


# ---------------------------------------------------------------------------
# Market-structure helpers
# ---------------------------------------------------------------------------

def detect_higher_highs_higher_lows(
    closes: pd.Series,
    highs: pd.Series,
    lows: pd.Series,
    lookback: int = 20,
) -> bool:
    """
    Return True if the recent `lookback` candles exhibit higher highs
    and higher lows (bullish market structure).
    """
    if len(closes) < lookback:
        return False

    h = highs.iloc[-lookback:].values
    l = lows.iloc[-lookback:].values

    # Simplified: compare first and second half averages
    mid = lookback // 2
    hh = h[mid:].mean() > h[:mid].mean()
    hl = l[mid:].mean() > l[:mid].mean()
    return bool(hh and hl)


def detect_consolidation(
    closes: pd.Series,
    lookback: int = 10,
    threshold_pct: float = 0.02,
) -> Tuple[bool, float, float]:
    """
    Detect a consolidation zone.
    Returns (is_consolidating, support, resistance).
    """
    if len(closes) < lookback:
        return False, 0.0, 0.0

    recent = closes.iloc[-lookback:]
    high = recent.max()
    low  = recent.min()
    rng  = (high - low) / low if low > 0 else 0.0
    return (rng < threshold_pct, float(low), float(high))


def detect_bull_flag(
    closes: pd.Series,
    highs:  pd.Series,
    lows:   pd.Series,
    volumes: pd.Series,
    pole_candles: int = 5,
    flag_candles: int = 8,
) -> bool:
    """
    Heuristic bull-flag detector:
    - Strong upward pole (>3% gain on above-avg volume)
    - Followed by tight sideways consolidation (flag)
    """
    total = pole_candles + flag_candles
    if len(closes) < total + 1:
        return False

    # Pole segment
    pole_close_start = closes.iloc[-(total + 1)]
    pole_close_end   = closes.iloc[-flag_candles - 1]
    pole_gain = (pole_close_end - pole_close_start) / pole_close_start if pole_close_start > 0 else 0.0

    # Flag segment
    flag_closes = closes.iloc[-flag_candles:]
    flag_range  = (flag_closes.max() - flag_closes.min()) / flag_closes.mean() if flag_closes.mean() > 0 else 1.0

    return pole_gain >= 0.03 and flag_range < 0.02


# ---------------------------------------------------------------------------
# Whale activity heuristic
# ---------------------------------------------------------------------------

def detect_whale_activity(
    volumes: pd.Series,
    closes:  pd.Series,
    lookback: int = 20,
    multiplier: float = 3.0,
) -> bool:
    """
    Return True if the most recent candle's volume is `multiplier` times
    the rolling average — a simple whale-activity proxy.
    """
    if len(volumes) < lookback:
        return False
    avg_vol   = volumes.iloc[-lookback:-1].mean()
    last_vol  = volumes.iloc[-1]
    last_body = abs(closes.iloc[-1] - closes.iloc[-2]) / closes.iloc[-2] if closes.iloc[-2] > 0 else 0.0
    return bool(last_vol >= avg_vol * multiplier and last_body > 0.005)


# ---------------------------------------------------------------------------
# Risk-level classifier
# ---------------------------------------------------------------------------

def classify_risk(confidence: float, atr_pct: float) -> str:
    """Return a human-readable risk label given confidence and ATR%."""
    if confidence >= 90 and atr_pct < 1.0:
        return "Low"
    if confidence >= 80 and atr_pct < 2.0:
        return "Medium"
    return "High"


# ---------------------------------------------------------------------------
# Timestamp helpers
# ---------------------------------------------------------------------------

def utc_now() -> datetime:
    return datetime.now(tz=timezone.utc)


def ts_to_str(ts: float) -> str:
    """Convert a UNIX timestamp (ms or s) to a UTC datetime string."""
    if ts > 1e12:  # milliseconds
        ts /= 1000
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


# ---------------------------------------------------------------------------
# Spread checker
# ---------------------------------------------------------------------------

def is_spread_acceptable(bid: float, ask: float) -> bool:
    """Return True if the spread is within the configured maximum."""
    if bid <= 0 or ask <= 0:
        return False
    spread_pct = (ask - bid) / bid * 100
    return spread_pct <= settings.max_spread_pct
