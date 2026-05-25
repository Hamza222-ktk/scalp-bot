"""
config.py — Centralised configuration for the Scalp Bot.

All runtime settings are loaded from environment variables (via .env).
This module exposes a single `settings` object used throughout the app.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List

from dotenv import load_dotenv

load_dotenv()


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _get_env(key: str, default: str = "") -> str:
    return os.getenv(key, default)


def _get_int(key: str, default: int = 0) -> int:
    try:
        return int(os.getenv(key, str(default)))
    except ValueError:
        return default


def _get_float(key: str, default: float = 0.0) -> float:
    try:
        return float(os.getenv(key, str(default)))
    except ValueError:
        return default


def _get_bool(key: str, default: bool = False) -> bool:
    val = os.getenv(key, str(default)).lower()
    return val in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------------
# Settings dataclass
# ---------------------------------------------------------------------------

@dataclass
class Settings:
    # ── Telegram ──────────────────────────────────────────────────────────
    telegram_bot_token: str = field(default_factory=lambda: _get_env("TELEGRAM_BOT_TOKEN"))
    telegram_chat_id: str   = field(default_factory=lambda: _get_env("TELEGRAM_CHAT_ID"))

    # ── Exchange ──────────────────────────────────────────────────────────
    exchange_id: str = field(default_factory=lambda: _get_env("EXCHANGE_ID", "binance"))
    # Keys are optional — public endpoints are used for scanning
    api_key:    str  = field(default_factory=lambda: _get_env("API_KEY"))
    api_secret: str  = field(default_factory=lambda: _get_env("API_SECRET"))

    # ── Scanner ───────────────────────────────────────────────────────────
    scan_interval: int   = field(default_factory=lambda: _get_int("SCAN_INTERVAL", 30))
    top_coins_limit: int = field(default_factory=lambda: _get_int("TOP_COINS_LIMIT", 100))
    quote_currency: str  = field(default_factory=lambda: _get_env("QUOTE_CURRENCY", "USDT"))

    # Min 24 h USD volume a coin must have to be considered
    min_volume_usd: float = field(default_factory=lambda: _get_float("MIN_VOLUME", 5_000_000.0))

    # ── Signal thresholds ─────────────────────────────────────────────────
    min_confidence: int      = field(default_factory=lambda: _get_int("MIN_CONFIDENCE", 80))
    max_active_signals: int  = field(default_factory=lambda: _get_int("MAX_ACTIVE_SIGNALS", 2))

    # Risk/Reward minimum ratio
    min_rr_ratio: float = field(default_factory=lambda: _get_float("MIN_RR_RATIO", 2.0))

    # Minimum volume relative to 20-period average (RVOL)
    min_rvol: float = field(default_factory=lambda: _get_float("MIN_RVOL", 1.5))

    # ── Take-profit / Stop-loss multipliers ───────────────────────────────
    tp1_pct: float = field(default_factory=lambda: _get_float("TP1_PCT", 1.0))
    tp2_pct: float = field(default_factory=lambda: _get_float("TP2_PCT", 2.0))
    atr_sl_mult: float = field(default_factory=lambda: _get_float("ATR_SL_MULT", 1.2))

    # ── Cooldown ──────────────────────────────────────────────────────────
    # Seconds to wait before re-signalling the same coin
    signal_cooldown: int = field(default_factory=lambda: _get_int("SIGNAL_COOLDOWN", 300))
    # Extra cooldown after a failed (SL-hit) trade
    failed_trade_cooldown: int = field(default_factory=lambda: _get_int("FAILED_TRADE_COOLDOWN", 600))

    # ── BTC volatility guard ──────────────────────────────────────────────
    # Max allowed BTC ATR% before we pause all signals
    btc_max_atr_pct: float = field(default_factory=lambda: _get_float("BTC_MAX_ATR_PCT", 3.0))

    # ── Spread guard ─────────────────────────────────────────────────────
    max_spread_pct: float = field(default_factory=lambda: _get_float("MAX_SPREAD_PCT", 0.15))

    # ── Timeframes ───────────────────────────────────────────────────────
    tf_entry: str  = field(default_factory=lambda: _get_env("TF_ENTRY",  "1m"))
    tf_main: str   = field(default_factory=lambda: _get_env("TF_MAIN",   "5m"))
    tf_confirm: str = field(default_factory=lambda: _get_env("TF_CONFIRM", "15m"))

    # ── Database ─────────────────────────────────────────────────────────
    db_path: str = field(default_factory=lambda: _get_env("DB_PATH", "data/scalp_bot.db"))

    # ── Logging ───────────────────────────────────────────────────────────
    log_level: str = field(default_factory=lambda: _get_env("LOG_LEVEL", "INFO"))
    log_dir: str   = field(default_factory=lambda: _get_env("LOG_DIR", "logs"))

    # ── Paper trading ─────────────────────────────────────────────────────
    paper_trading: bool = field(default_factory=lambda: _get_bool("PAPER_TRADING", True))

    # ── Proxy (for regions where Telegram is blocked) ──────────────
    # Format: socks5://host:port  or  http://host:port
    # Leave empty to disable
    proxy_url: str = field(default_factory=lambda: _get_env("PROXY_URL", ""))

    # ── WebSocket ─────────────────────────────────────────────────
    ws_reconnect_delay: int = field(default_factory=lambda: _get_int("WS_RECONNECT_DELAY", 5))

    # ── Supported exchanges (read-only manifest) ──────────────────────────
    supported_exchanges: List[str] = field(default_factory=lambda: [
        "binance", "bybit", "kucoin", "bingx", "okx"
    ])

    # ── RSI thresholds ────────────────────────────────────────────────────
    rsi_oversold_min: float = field(default_factory=lambda: _get_float("RSI_OVERSOLD_MIN", 35.0))
    rsi_oversold_max: float = field(default_factory=lambda: _get_float("RSI_OVERSOLD_MAX", 45.0))
    rsi_overbought: float   = field(default_factory=lambda: _get_float("RSI_OVERBOUGHT", 70.0))

    def validate(self) -> None:
        """Raise ValueError if critical settings are missing."""
        if not self.telegram_bot_token:
            raise ValueError("TELEGRAM_BOT_TOKEN is not set in .env")
        if not self.telegram_chat_id:
            raise ValueError("TELEGRAM_CHAT_ID is not set in .env")
        if self.exchange_id not in self.supported_exchanges:
            raise ValueError(
                f"Exchange '{self.exchange_id}' not supported. "
                f"Choose from: {self.supported_exchanges}"
            )


# Singleton — import this everywhere
settings = Settings()
