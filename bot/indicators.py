"""
indicators.py — Technical indicator calculations for the Scalp Bot.

Pure pandas + numpy implementation — NO pandas-ta dependency.
This ensures compatibility with Python 3.14+ and any environment.

All functions accept a pandas DataFrame with OHLCV columns and return
a DataFrame enriched with indicator columns.

Required DataFrame columns: open, high, low, close, volume
All column names are lowercase.
"""

from __future__ import annotations

from typing import Optional, Tuple

import numpy as np
import pandas as pd

from bot.config import settings
from bot.utils import get_logger

log = get_logger("indicators")


# ---------------------------------------------------------------------------
# Column-name constants
# ---------------------------------------------------------------------------

class Col:
    # Candle
    OPEN   = "open"
    HIGH   = "high"
    LOW    = "low"
    CLOSE  = "close"
    VOLUME = "volume"

    # EMAs
    EMA20  = "ema20"
    EMA50  = "ema50"
    EMA200 = "ema200"

    # RSI
    RSI    = "rsi"

    # MACD
    MACD        = "macd"
    MACD_HIST   = "macd_hist"
    MACD_SIGNAL = "macd_signal"

    # ATR
    ATR     = "atr"
    ATR_PCT = "atr_pct"

    # Volume
    VOL_MA = "vol_ma"
    RVOL   = "rvol"

    # Bollinger Bands
    BB_UPPER = "bb_upper"
    BB_LOWER = "bb_lower"
    BB_MID   = "bb_mid"

    # Stochastic
    STOCH_K = "stoch_k"
    STOCH_D = "stoch_d"

    # Derived signals
    BULLISH_STRUCTURE = "bullish_structure"
    BULL_FLAG         = "bull_flag"
    WHALE_ACTIVITY    = "whale_activity"
    CONSOLIDATION     = "consolidation"
    SUPPORT           = "support"
    RESISTANCE        = "resistance"


# ---------------------------------------------------------------------------
# Pure-Python indicator implementations
# ---------------------------------------------------------------------------

def _ema(series: pd.Series, period: int) -> pd.Series:
    """Exponential Moving Average."""
    return series.ewm(span=period, adjust=False).mean()


def _rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Relative Strength Index using Wilder smoothing (EMA)."""
    delta = series.diff()
    gain  = delta.clip(lower=0)
    loss  = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs  = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return rsi


def _macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
          ) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """MACD line, signal line, histogram."""
    ema_fast   = _ema(series, fast)
    ema_slow   = _ema(series, slow)
    macd_line  = ema_fast - ema_slow
    signal_line = _ema(macd_line, signal)
    histogram  = macd_line - signal_line
    return macd_line, signal_line, histogram


def _atr(high: pd.Series, low: pd.Series, close: pd.Series,
         period: int = 14) -> pd.Series:
    """Average True Range."""
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low  - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def _bollinger(series: pd.Series, period: int = 20, std: float = 2.0
               ) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """Bollinger Bands: upper, mid, lower."""
    mid   = series.rolling(period).mean()
    sigma = series.rolling(period).std(ddof=0)
    upper = mid + std * sigma
    lower = mid - std * sigma
    return upper, mid, lower


def _stochastic(high: pd.Series, low: pd.Series, close: pd.Series,
                k_period: int = 14, d_period: int = 3
                ) -> Tuple[pd.Series, pd.Series]:
    """Stochastic Oscillator %K and %D."""
    lowest_low   = low.rolling(k_period).min()
    highest_high = high.rolling(k_period).max()
    denom = (highest_high - lowest_low).replace(0, np.nan)
    k = 100 * (close - lowest_low) / denom
    d = k.rolling(d_period).mean()
    return k, d


# ---------------------------------------------------------------------------
# Core indicator engine
# ---------------------------------------------------------------------------

def add_all_indicators(df: pd.DataFrame, vol_ma_period: int = 20) -> pd.DataFrame:
    """
    Add all technical indicators to `df`.
    Returns a new enriched DataFrame.
    """
    if df is None or len(df) < 50:
        log.debug("DataFrame too short for indicators (need >=50 rows)")
        return df

    df = df.copy()

    close  = df[Col.CLOSE]
    high   = df[Col.HIGH]
    low    = df[Col.LOW]
    volume = df[Col.VOLUME]

    # ── EMAs ─────────────────────────────────────────────────────────────
    df[Col.EMA20]  = _ema(close, 20)
    df[Col.EMA50]  = _ema(close, 50)
    df[Col.EMA200] = _ema(close, 200)

    # ── RSI ───────────────────────────────────────────────────────────────
    df[Col.RSI] = _rsi(close, 14)

    # ── MACD ──────────────────────────────────────────────────────────────
    macd_line, macd_sig, macd_hist = _macd(close, 12, 26, 9)
    df[Col.MACD]        = macd_line
    df[Col.MACD_SIGNAL] = macd_sig
    df[Col.MACD_HIST]   = macd_hist

    # ── ATR ───────────────────────────────────────────────────────────────
    df[Col.ATR]     = _atr(high, low, close, 14)
    df[Col.ATR_PCT] = df[Col.ATR] / close * 100

    # ── Volume ────────────────────────────────────────────────────────────
    df[Col.VOL_MA] = volume.rolling(vol_ma_period).mean()
    df[Col.RVOL]   = volume / df[Col.VOL_MA]

    # ── Bollinger Bands ────────────────────────────────────────────────────
    bb_upper, bb_mid, bb_lower = _bollinger(close, 20, 2.0)
    df[Col.BB_UPPER] = bb_upper
    df[Col.BB_MID]   = bb_mid
    df[Col.BB_LOWER] = bb_lower

    # ── Stochastic ────────────────────────────────────────────────────────
    stoch_k, stoch_d = _stochastic(high, low, close)
    df[Col.STOCH_K] = stoch_k
    df[Col.STOCH_D] = stoch_d

    # ── Derived structure signals ──────────────────────────────────────────
    _add_structure_signals(df)

    return df


# ---------------------------------------------------------------------------
# Structure signals
# ---------------------------------------------------------------------------

def _add_structure_signals(df: pd.DataFrame) -> None:
    """Annotate the last row with Boolean structure signal columns."""
    n = len(df)
    if n < 30:
        return

    closes  = df[Col.CLOSE]
    highs   = df[Col.HIGH]
    lows    = df[Col.LOW]
    volumes = df[Col.VOLUME]

    # Higher highs / higher lows (bullish market structure)
    lookback = min(20, n)
    mid = lookback // 2
    h = highs.iloc[-lookback:].values
    l = lows.iloc[-lookback:].values
    hh = h[mid:].mean() > h[:mid].mean()
    hl = l[mid:].mean() > l[:mid].mean()
    df.loc[df.index[-1], Col.BULLISH_STRUCTURE] = bool(hh and hl)

    # Bull flag
    pole, flag = 5, 8
    total = pole + flag
    if n >= total + 1:
        pole_gain = (closes.iloc[-flag - 1] - closes.iloc[-total - 1]) / closes.iloc[-total - 1]
        flag_cls  = closes.iloc[-flag:]
        flag_rng  = (flag_cls.max() - flag_cls.min()) / flag_cls.mean() if flag_cls.mean() > 0 else 1.0
        df.loc[df.index[-1], Col.BULL_FLAG] = bool(pole_gain >= 0.03 and flag_rng < 0.02)
    else:
        df.loc[df.index[-1], Col.BULL_FLAG] = False

    # Whale activity
    lb2      = min(20, n - 1)
    avg_vol  = volumes.iloc[-lb2 - 1:-1].mean()
    last_vol = volumes.iloc[-1]
    last_body = abs(closes.iloc[-1] - closes.iloc[-2]) / closes.iloc[-2] if closes.iloc[-2] > 0 else 0.0
    df.loc[df.index[-1], Col.WHALE_ACTIVITY] = bool(last_vol >= avg_vol * 3.0 and last_body > 0.005)

    # Consolidation (support / resistance)
    lb3   = min(10, n)
    recent = closes.iloc[-lb3:]
    high_c = float(recent.max())
    low_c  = float(recent.min())
    rng    = (high_c - low_c) / low_c if low_c > 0 else 1.0
    df.loc[df.index[-1], Col.CONSOLIDATION] = bool(rng < 0.02)
    df.loc[df.index[-1], Col.SUPPORT]       = low_c
    df.loc[df.index[-1], Col.RESISTANCE]    = high_c


# ---------------------------------------------------------------------------
# Signal extractors (operate on the LAST row of an enriched DataFrame)
# ---------------------------------------------------------------------------

def get_ema_signal(df: pd.DataFrame) -> Tuple[bool, str]:
    """Bullish when: price > EMA200, EMA20 > EMA50, bullish structure."""
    row    = df.iloc[-1]
    price  = row[Col.CLOSE]
    ema20  = row.get(Col.EMA20,  np.nan)
    ema50  = row.get(Col.EMA50,  np.nan)
    ema200 = row.get(Col.EMA200, np.nan)

    if any(np.isnan(v) for v in [ema20, ema50, ema200]):
        return False, "EMA data unavailable"

    above200        = price > ema200
    ema_aligned     = ema20 > ema50
    bull_structure  = bool(row.get(Col.BULLISH_STRUCTURE, False))

    if above200 and ema_aligned and bull_structure:
        return True, "Price>EMA200, EMA20>EMA50, HH/HL"

    reasons = []
    if not above200:     reasons.append("Price<EMA200")
    if not ema_aligned:  reasons.append("EMA20<EMA50")
    if not bull_structure: reasons.append("No bullish structure")
    return False, "; ".join(reasons)


def get_rsi_signal(df: pd.DataFrame) -> Tuple[bool, str]:
    """RSI rebound from 35–45 zone and not overbought."""
    if len(df) < 5:
        return False, "Insufficient data"

    row     = df.iloc[-1]
    rsi_now = row.get(Col.RSI, np.nan)
    if np.isnan(rsi_now):
        return False, "RSI unavailable"

    prev_rsi = df[Col.RSI].iloc[-5:-1].dropna()
    if len(prev_rsi) == 0:
        return False, "RSI history unavailable"

    rsi_min       = prev_rsi.min()
    rebounding    = (settings.rsi_oversold_min <= rsi_min <= settings.rsi_oversold_max and rsi_now > rsi_min)
    not_overbought = rsi_now < settings.rsi_overbought

    # Bullish divergence: price lower low, RSI higher low
    closes    = df[Col.CLOSE].iloc[-10:]
    rsi_vals  = df[Col.RSI].iloc[-10:].dropna()
    divergence = False
    if len(closes) >= 4 and len(rsi_vals) >= 4:
        divergence = bool(closes.iloc[-1] < closes.iloc[-4] and rsi_vals.iloc[-1] > rsi_vals.iloc[-4])

    if not_overbought and (rebounding or divergence):
        reason = ("RSI rebound" if rebounding else "") + (" + Bullish divergence" if divergence else "")
        return True, reason.strip(" + ")
    if not not_overbought:
        return False, f"RSI overbought ({rsi_now:.1f})"
    return False, f"RSI not in rebound zone ({rsi_now:.1f})"


def get_macd_signal(df: pd.DataFrame) -> Tuple[bool, str]:
    """MACD bullish crossover + histogram positive and growing."""
    if len(df) < 3:
        return False, "Insufficient data"

    hist_now  = df[Col.MACD_HIST].iloc[-1]
    hist_prev = df[Col.MACD_HIST].iloc[-2]
    macd_now  = df[Col.MACD].iloc[-1]
    sig_now   = df[Col.MACD_SIGNAL].iloc[-1]
    macd_prev = df[Col.MACD].iloc[-2]
    sig_prev  = df[Col.MACD_SIGNAL].iloc[-2]

    for v in [hist_now, hist_prev, macd_now, sig_now]:
        if np.isnan(v):
            return False, "MACD data unavailable"

    crossover          = (macd_prev <= sig_prev) and (macd_now > sig_now)
    histogram_positive = hist_now > 0
    momentum_increasing = hist_now > hist_prev

    if crossover and histogram_positive and momentum_increasing:
        return True, "MACD bullish crossover + histogram positive"
    if histogram_positive and momentum_increasing:
        return True, "MACD histogram positive & growing"

    reasons = []
    if not histogram_positive:  reasons.append("Histogram negative")
    if not momentum_increasing: reasons.append("Momentum decreasing")
    return False, "; ".join(reasons) or "No MACD signal"


def get_volume_signal(df: pd.DataFrame) -> Tuple[bool, str]:
    """Volume spike: RVOL >= threshold."""
    row  = df.iloc[-1]
    rvol = row.get(Col.RVOL, np.nan)
    if np.isnan(rvol):
        return False, "RVOL unavailable"
    if rvol >= settings.min_rvol:
        return True, f"RVOL {rvol:.2f}x (above {settings.min_rvol}x)"
    return False, f"RVOL {rvol:.2f}x below {settings.min_rvol}x"


def get_breakout_signal(df: pd.DataFrame) -> Tuple[bool, str]:
    """Consolidation breakout, bull-flag breakout, or support bounce."""
    if len(df) < 15:
        return False, "Insufficient data"

    row          = df.iloc[-1]
    close        = row[Col.CLOSE]
    consolidation = bool(row.get(Col.CONSOLIDATION, False))
    resistance   = float(row.get(Col.RESISTANCE, 0.0))
    support      = float(row.get(Col.SUPPORT, 0.0))

    if consolidation and resistance > 0 and close > resistance:
        return True, "Consolidation breakout above resistance"
    if support > 0 and abs(close - support) / support < 0.005:
        return True, "Bounce off support level"
    if bool(row.get(Col.BULL_FLAG, False)):
        return True, "Bull flag breakout"
    return False, "No breakout detected"


def calculate_entry_zone(df: pd.DataFrame) -> Tuple[float, float]:
    """Return (entry_low, entry_high) based on ATR."""
    close = float(df[Col.CLOSE].iloc[-1])
    atr   = df[Col.ATR].iloc[-1]
    if np.isnan(atr):
        atr = close * 0.005
    return close - atr * 0.3, close + atr * 0.3


def calculate_stop_loss(df: pd.DataFrame) -> float:
    """ATR-based stop-loss, floored at support."""
    row     = df.iloc[-1]
    close   = float(row[Col.CLOSE])
    atr     = row.get(Col.ATR, np.nan)
    support = float(row.get(Col.SUPPORT, 0.0))

    if np.isnan(atr):
        atr = close * 0.01

    atr_sl     = close - settings.atr_sl_mult * atr
    support_sl = support * 0.998 if support > 0 else 0.0
    sl = max(atr_sl, support_sl) if support_sl > 0 else atr_sl
    return max(sl, 0.0)


def get_atr_pct(df: pd.DataFrame) -> float:
    """Current ATR as % of price."""
    return float(df.iloc[-1].get(Col.ATR_PCT, 0.0))
