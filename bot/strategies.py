"""
strategies.py — Signal generation & AI confidence scoring engine.

Combines signals from indicators.py into a unified ScalpSignal,
applies market filters, and assigns an AI confidence score (1–100).

Only signals >= MIN_CONFIDENCE are returned by `evaluate_symbol()`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from bot.config import settings
from bot.indicators import (
    Col,
    add_all_indicators,
    calculate_entry_zone,
    calculate_stop_loss,
    get_atr_pct,
    get_breakout_signal,
    get_ema_signal,
    get_macd_signal,
    get_rsi_signal,
    get_volume_signal,
)
from bot.utils import classify_risk, get_logger

log = get_logger("strategies")


# ---------------------------------------------------------------------------
# Signal dataclass
# ---------------------------------------------------------------------------

@dataclass
class ScalpSignal:
    symbol:        str
    exchange:      str
    direction:     str              # "LONG" (only LONG for spot scalps)
    entry_low:     float
    entry_high:    float
    tp1:           float
    tp2:           float
    stop_loss:     float
    confidence:    float            # 0–100
    risk_level:    str              # Low / Medium / High
    timeframe:     str
    confirmations: List[str]        # human-readable list of passing checks
    atr_pct:       float
    rvol:          float
    rsi:           float
    # Detailed sub-scores for transparency
    score_breakdown: Dict[str, float] = field(default_factory=dict)
    # Whale / whale flags
    whale_detected: bool = False
    bull_flag:      bool = False
    timestamp:      float = 0.0     # Unix timestamp (seconds)


# ---------------------------------------------------------------------------
# Confidence scoring weights
# ---------------------------------------------------------------------------

SCORE_WEIGHTS: Dict[str, float] = {
    "trend":         20.0,   # EMA alignment + bullish structure
    "rsi":           15.0,   # RSI quality
    "macd":          15.0,   # MACD signal
    "volume":        15.0,   # RVOL
    "breakout":      15.0,   # Breakout pattern
    "btc_condition": 10.0,   # BTC trend filter
    "mtf_alignment": 10.0,   # Multi-timeframe agreement
}
TOTAL_WEIGHT = sum(SCORE_WEIGHTS.values())  # 100


# ---------------------------------------------------------------------------
# BTC market-condition cache (populated externally by scanner.py)
# ---------------------------------------------------------------------------

class BTCCondition:
    """Shared singleton updated by scanner before each scan cycle."""
    is_bullish:  bool  = True
    atr_pct:     float = 0.0
    rsi:         float = 50.0
    trend_score: float = 1.0   # 0–1 normalised


btc_cond = BTCCondition()


# ---------------------------------------------------------------------------
# Core signal evaluator
# ---------------------------------------------------------------------------

def evaluate_symbol(
    symbol: str,
    exchange: str,
    df_1m:  pd.DataFrame,
    df_5m:  pd.DataFrame,
    df_15m: pd.DataFrame,
) -> Optional[ScalpSignal]:
    """
    Analyse the three timeframes for `symbol` and return a ScalpSignal
    if confidence >= MIN_CONFIDENCE, else None.
    """
    try:
        # Enrich each timeframe with indicators
        df_1m  = add_all_indicators(df_1m)
        df_5m  = add_all_indicators(df_5m)
        df_15m = add_all_indicators(df_15m)

        if df_5m is None or len(df_5m) < 60:
            return None

        # ── Market filters ────────────────────────────────────────────────
        if _market_filters_block(df_5m, symbol):
            return None

        # ── Individual indicator signals (on 5m primary) ─────────────────
        ema_ok,   ema_reason   = get_ema_signal(df_5m)
        rsi_ok,   rsi_reason   = get_rsi_signal(df_5m)
        macd_ok,  macd_reason  = get_macd_signal(df_5m)
        vol_ok,   vol_reason   = get_volume_signal(df_5m)
        brk_ok,   brk_reason   = get_breakout_signal(df_5m)

        # Need at least 3/5 primary signals
        primary_pass = sum([ema_ok, rsi_ok, macd_ok, vol_ok, brk_ok])
        if primary_pass < 3:
            log.debug(f"{symbol}: Only {primary_pass}/5 primary signals pass")
            return None

        # ── Multi-timeframe alignment ─────────────────────────────────────
        mtf_score = _mtf_alignment_score(df_1m, df_5m, df_15m)

        # ── Confidence scoring ────────────────────────────────────────────
        scores = _compute_scores(
            df_5m, ema_ok, rsi_ok, macd_ok, vol_ok, brk_ok, mtf_score
        )
        confidence = sum(scores.values())

        if confidence < settings.min_confidence:
            log.debug(f"{symbol}: Confidence {confidence:.1f} < {settings.min_confidence}")
            return None

        # ── Price targets ─────────────────────────────────────────────────
        entry_low, entry_high = calculate_entry_zone(df_5m)
        entry_mid = (entry_low + entry_high) / 2
        tp1 = entry_mid * (1 + settings.tp1_pct / 100)
        tp2 = entry_mid * (1 + settings.tp2_pct / 100)
        sl  = calculate_stop_loss(df_5m)

        # Risk/reward check
        if sl >= entry_low:
            log.debug(f"{symbol}: SL {sl:.6f} >= entry {entry_low:.6f}")
            return None
        risk   = entry_mid - sl
        reward = tp2 - entry_mid
        if risk <= 0 or (reward / risk) < settings.min_rr_ratio:
            log.debug(f"{symbol}: R/R {reward/risk:.2f} below {settings.min_rr_ratio}")
            return None

        # ── Compile confirmations list ────────────────────────────────────
        confirmations = _build_confirmations(
            ema_ok, rsi_ok, macd_ok, vol_ok, brk_ok,
            ema_reason, rsi_reason, macd_reason, vol_reason, brk_reason
        )

        row = df_5m.iloc[-1]
        atr_pct = get_atr_pct(df_5m)
        rvol    = float(row.get(Col.RVOL,    0.0))
        rsi_val = float(row.get(Col.RSI,     50.0))
        whale   = bool(row.get(Col.WHALE_ACTIVITY, False))
        bull_f  = bool(row.get(Col.BULL_FLAG, False))

        import time
        return ScalpSignal(
            symbol        = symbol,
            exchange      = exchange,
            direction     = "LONG",
            entry_low     = round(entry_low, 8),
            entry_high    = round(entry_high, 8),
            tp1           = round(tp1, 8),
            tp2           = round(tp2, 8),
            stop_loss     = round(sl, 8),
            confidence    = round(confidence, 1),
            risk_level    = classify_risk(confidence, atr_pct),
            timeframe     = f"{settings.tf_main} Scalping",
            confirmations = confirmations,
            atr_pct       = round(atr_pct, 4),
            rvol          = round(rvol, 2),
            rsi           = round(rsi_val, 1),
            score_breakdown = {k: round(v, 2) for k, v in scores.items()},
            whale_detected = whale,
            bull_flag      = bull_f,
            timestamp      = time.time(),
        )

    except Exception as exc:
        log.exception(f"Error evaluating {symbol}: {exc}")
        return None


# ---------------------------------------------------------------------------
# Helper: market-filter block
# ---------------------------------------------------------------------------

def _market_filters_block(df: pd.DataFrame, symbol: str) -> bool:
    """Return True if any market filter BLOCKS this trade."""
    row = df.iloc[-1]

    # BTC volatility guard
    if btc_cond.atr_pct > settings.btc_max_atr_pct:
        log.debug(f"{symbol}: Blocked — BTC ATR% {btc_cond.atr_pct:.2f} too high")
        return True

    # BTC must be bullish
    if not btc_cond.is_bullish:
        log.debug(f"{symbol}: Blocked — BTC not bullish")
        return True

    # ATR sanity (symbol itself)
    atr_pct = float(row.get(Col.ATR_PCT, 0.0))
    if atr_pct > 5.0:  # Too volatile
        log.debug(f"{symbol}: Blocked — ATR% {atr_pct:.2f} too high")
        return True

    # Volume sanity
    rvol = float(row.get(Col.RVOL, 0.0))
    if rvol < 0.3:  # Extremely thin volume
        log.debug(f"{symbol}: Blocked — RVOL {rvol:.2f} too low")
        return True

    # False-breakout guard: if previous 3 candles all closed lower after
    # a breakout attempt, we flag it as a fake
    if _detect_false_breakout(df):
        log.debug(f"{symbol}: Blocked — false breakout detected")
        return True

    return False


def _detect_false_breakout(df: pd.DataFrame, lookback: int = 5) -> bool:
    """
    Heuristic: if the price has been repeatedly failing to hold above
    a resistance level over the last `lookback` candles.
    """
    if len(df) < lookback + 2:
        return False

    highs  = df[Col.HIGH].iloc[-lookback:]
    closes = df[Col.CLOSE].iloc[-lookback:]
    # If close consistently < recent high (unable to hold breakout)
    failed = (closes < highs * 0.995).sum()
    return int(failed) >= lookback - 1


# ---------------------------------------------------------------------------
# Helper: multi-timeframe alignment
# ---------------------------------------------------------------------------

def _mtf_alignment_score(
    df_1m: pd.DataFrame,
    df_5m: pd.DataFrame,
    df_15m: pd.DataFrame,
) -> float:
    """Return a 0–1 score based on how aligned the three timeframes are."""
    scores = []
    for df in [df_1m, df_5m, df_15m]:
        if df is None or len(df) < 30:
            scores.append(0.5)
            continue
        ema_ok, _ = get_ema_signal(df)
        rsi_ok, _ = get_rsi_signal(df)
        vol_ok, _ = get_volume_signal(df)
        scores.append((int(ema_ok) + int(rsi_ok) + int(vol_ok)) / 3.0)

    return float(np.mean(scores))


# ---------------------------------------------------------------------------
# Helper: component scoring
# ---------------------------------------------------------------------------

def _compute_scores(
    df: pd.DataFrame,
    ema_ok:  bool,
    rsi_ok:  bool,
    macd_ok: bool,
    vol_ok:  bool,
    brk_ok:  bool,
    mtf_score: float,
) -> Dict[str, float]:
    """
    Compute weighted sub-scores. Each component returns 0–weight points.
    """
    row    = df.iloc[-1]
    scores: Dict[str, float] = {}

    # Trend (0–20)
    trend_base = 10.0 if ema_ok else 0.0
    structure  = 5.0 if bool(row.get(Col.BULLISH_STRUCTURE, False)) else 0.0
    bull_flag  = 5.0 if bool(row.get(Col.BULL_FLAG, False)) else 0.0
    scores["trend"] = min(trend_base + structure + bull_flag, SCORE_WEIGHTS["trend"])

    # RSI quality (0–15)
    rsi_val = float(row.get(Col.RSI, 50.0))
    if rsi_ok:
        # Better score when RSI is closer to 40 (sweet-spot rebound)
        dist = abs(rsi_val - 40.0)
        rsi_score = SCORE_WEIGHTS["rsi"] * max(0, 1 - dist / 30)
    else:
        rsi_score = 0.0
    scores["rsi"] = rsi_score

    # MACD (0–15)
    if macd_ok:
        hist_now  = float(row.get(Col.MACD_HIST, 0.0))
        hist_prev = float(df[Col.MACD_HIST].iloc[-2])
        momentum_ratio = min(hist_now / (abs(hist_prev) + 1e-9), 2.0) / 2.0
        scores["macd"] = SCORE_WEIGHTS["macd"] * (0.7 + 0.3 * momentum_ratio)
    else:
        scores["macd"] = 0.0

    # Volume (0–15)
    rvol = float(row.get(Col.RVOL, 0.0))
    if vol_ok:
        # Scale: 1.5x = 50 %, 3x = 100 % of weight
        vol_ratio = min(rvol / 3.0, 1.0)
        scores["volume"] = SCORE_WEIGHTS["volume"] * (0.5 + 0.5 * vol_ratio)
    else:
        scores["volume"] = 0.0

    # Breakout (0–15)
    scores["breakout"] = SCORE_WEIGHTS["breakout"] if brk_ok else 0.0

    # BTC condition (0–10)
    scores["btc_condition"] = SCORE_WEIGHTS["btc_condition"] * btc_cond.trend_score

    # MTF alignment (0–10)
    scores["mtf_alignment"] = SCORE_WEIGHTS["mtf_alignment"] * mtf_score

    return scores


# ---------------------------------------------------------------------------
# Helper: build confirmation labels
# ---------------------------------------------------------------------------

def _build_confirmations(
    ema_ok:  bool, rsi_ok:  bool, macd_ok: bool, vol_ok:  bool, brk_ok: bool,
    ema_r:   str,  rsi_r:   str,  macd_r:  str,  vol_r:   str,  brk_r:  str,
) -> List[str]:
    out: List[str] = []
    if ema_ok:
        out.append("EMA Bullish Trend")
    if rsi_ok:
        out.append("RSI Rebound")
    if macd_ok:
        out.append("MACD Cross")
    if vol_ok:
        out.append("Volume Spike")
    if brk_ok:
        out.append("Breakout Confirmed")
    return out


# ---------------------------------------------------------------------------
# Paper-trade outcome tracker
# ---------------------------------------------------------------------------

class PaperTrade:
    """Minimal paper-trade simulator updated externally by scanner."""
    def __init__(self, signal: ScalpSignal) -> None:
        self.signal    = signal
        self.entry     = (signal.entry_low + signal.entry_high) / 2
        self.tp1_hit   = False
        self.tp2_hit   = False
        self.sl_hit    = False
        self.closed    = False
        self.pnl_pct   = 0.0

    def update(self, current_price: float) -> None:
        if self.closed:
            return
        if current_price >= self.signal.tp2:
            self.tp2_hit = True
            self.pnl_pct = (self.signal.tp2 - self.entry) / self.entry * 100
            self.closed  = True
        elif current_price >= self.signal.tp1:
            self.tp1_hit = True
            # Trail stop to breakeven
            self.signal.stop_loss = self.entry
        elif current_price <= self.signal.stop_loss:
            self.sl_hit = True
            self.pnl_pct = (self.signal.stop_loss - self.entry) / self.entry * 100
            self.closed  = True
