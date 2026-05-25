"""
telegram_bot.py — Telegram bot interface for the Scalp Bot.

Commands:
  /start    — Welcome message
  /help     — Command list
  /status   — Bot & exchange health
  /signals  — Recent signals
  /topcoins — Best-performing coins from DB
  /market   — Current BTC market condition
  /settings — Display current settings

Features:
  - Professional signal formatting
  - Inline keyboard buttons on signals
  - Duplicate-send prevention (MD5-based)
  - Rate-limit-safe (queues outbound messages)
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import time
from typing import Any, Dict, Optional, Set

from telegram import (
    Bot,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from bot.config import settings
from bot.database import db
from bot.strategies import ScalpSignal, btc_cond
from bot.utils import fmt_price, get_logger, ts_to_str, utc_now

log = get_logger("telegram_bot")


# ---------------------------------------------------------------------------
# Duplicate-prevention cache
# ---------------------------------------------------------------------------

_sent_hashes: Set[str] = set()
_MAX_HASH_CACHE = 500


def _signal_hash(signal: ScalpSignal) -> str:
    """MD5 of (symbol, entry_low, entry_high) to detect duplicate sends."""
    raw = f"{signal.symbol}:{signal.entry_low:.6f}:{signal.entry_high:.6f}"
    return hashlib.md5(raw.encode()).hexdigest()


def _is_duplicate(signal: ScalpSignal) -> bool:
    h = _signal_hash(signal)
    if h in _sent_hashes:
        return True
    # Prune old entries to keep memory bounded
    if len(_sent_hashes) >= _MAX_HASH_CACHE:
        _sent_hashes.clear()
    _sent_hashes.add(h)
    return False


# ---------------------------------------------------------------------------
# Signal message formatter
# ---------------------------------------------------------------------------

def format_signal_message(signal: ScalpSignal) -> str:
    """Return a beautifully formatted Telegram HTML signal message."""

    conf_bar = _confidence_bar(signal.confidence)
    confirmations_text = "\n".join(
        f"  ✅ {c}" for c in signal.confirmations
    )
    whale_line = "\n🐋 <b>Whale Activity Detected!</b>" if signal.whale_detected else ""
    bull_flag_line = "\n🚩 <b>Bull Flag Pattern</b>" if signal.bull_flag else ""

    risk_emoji = {"Low": "🟢", "Medium": "🟡", "High": "🔴"}.get(signal.risk_level, "⚪")

    entry_low  = fmt_price(signal.entry_low)
    entry_high = fmt_price(signal.entry_high)
    tp1        = fmt_price(signal.tp1)
    tp2        = fmt_price(signal.tp2)
    sl         = fmt_price(signal.stop_loss)
    entry_mid  = (signal.entry_low + signal.entry_high) / 2

    # Calculate TP % gains from midpoint
    tp1_pct = (signal.tp1 - entry_mid) / entry_mid * 100
    tp2_pct = (signal.tp2 - entry_mid) / entry_mid * 100
    sl_pct  = (entry_mid - signal.stop_loss) / entry_mid * 100
    rr      = tp2_pct / sl_pct if sl_pct > 0 else 0

    timestamp_str = ts_to_str(signal.timestamp)

    return (
        "🚀 <b>HIGH QUALITY SCALP SIGNAL</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"💰 <b>Coin:</b>  <code>{html.escape(signal.symbol)}</code>\n"
        f"🏦 <b>Exchange:</b>  {signal.exchange.upper()}\n"
        f"📈 <b>Direction:</b>  LONG\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📍 <b>Entry Zone:</b>\n"
        f"   <code>{entry_low}</code>  —  <code>{entry_high}</code>\n\n"
        f"🎯 <b>Targets:</b>\n"
        f"   TP1: <code>{tp1}</code>  <i>(+{tp1_pct:.2f}%)</i>\n"
        f"   TP2: <code>{tp2}</code>  <i>(+{tp2_pct:.2f}%)</i>\n\n"
        f"🛑 <b>Stop Loss:</b>\n"
        f"   <code>{sl}</code>  <i>(-{sl_pct:.2f}%)</i>\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 <b>Confirmations:</b>\n"
        f"{confirmations_text}\n\n"
        f"🔥 <b>Confidence Score:</b>\n"
        f"   {conf_bar}  <b>{signal.confidence:.1f}%</b>\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏰ <b>Timeframe:</b>  {signal.timeframe}\n"
        f"{risk_emoji} <b>Risk Level:</b>  {signal.risk_level}\n"
        f"📐 <b>R/R Ratio:</b>  1:{rr:.1f}\n"
        f"📉 <b>RSI:</b>  {signal.rsi:.1f}   "
        f"📦 <b>RVOL:</b>  {signal.rvol:.2f}x"
        f"{whale_line}{bull_flag_line}\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🕐 <i>{timestamp_str}</i>\n"
        f"⚠️ <i>DYOR — Not financial advice</i>"
    )


def _confidence_bar(confidence: float, width: int = 10) -> str:
    """Return a visual progress bar for the confidence score."""
    filled = int(round(confidence / 100 * width))
    bar = "█" * filled + "░" * (width - filled)
    return f"[{bar}]"


def _signal_keyboard(signal: ScalpSignal) -> InlineKeyboardMarkup:
    """Return inline keyboard for a signal message."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Chart", url=f"https://www.tradingview.com/chart/?symbol={signal.exchange.upper()}:{signal.symbol.replace('/', '')}"),
            InlineKeyboardButton("💹 Exchange", url=f"https://www.binance.com/en/trade/{signal.symbol.replace('/', '_')}"),
        ],
        [
            InlineKeyboardButton("✅ Mark TP Hit", callback_data=f"tp:{signal.symbol}"),
            InlineKeyboardButton("❌ Mark SL Hit", callback_data=f"sl:{signal.symbol}"),
        ],
    ])


# ---------------------------------------------------------------------------
# TelegramBot class
# ---------------------------------------------------------------------------

class TelegramBot:
    """
    Wraps python-telegram-bot Application.
    Exposes `send_signal()` for the scanner and starts the polling loop.
    """

    def __init__(self, scanner_ref: Any = None) -> None:
        self._scanner = scanner_ref
        self._app: Optional[Application] = None
        self._message_queue: asyncio.Queue = asyncio.Queue()

    # ── Lifecycle ─────────────────────────────────────────────────────────

    async def start(self, scanner_ref: Any = None) -> None:
        if scanner_ref:
            self._scanner = scanner_ref

        # Build the Application, optionally routing through a proxy
        builder = Application.builder().token(settings.telegram_bot_token)

        if settings.proxy_url:
            from telegram.request import HTTPXRequest
            request = HTTPXRequest(proxy=settings.proxy_url)
            builder = builder.request(request).get_updates_request(
                HTTPXRequest(proxy=settings.proxy_url)
            )
            log.info(f"Telegram using proxy: {settings.proxy_url}")

        # Increase connection timeouts for slow/proxied connections
        builder = builder.connect_timeout(30).read_timeout(30).write_timeout(30)

        self._app = builder.build()

        # Register command handlers
        self._app.add_handler(CommandHandler("start",    self._cmd_start))
        self._app.add_handler(CommandHandler("help",     self._cmd_help))
        self._app.add_handler(CommandHandler("status",   self._cmd_status))
        self._app.add_handler(CommandHandler("signals",  self._cmd_signals))
        self._app.add_handler(CommandHandler("topcoins", self._cmd_topcoins))
        self._app.add_handler(CommandHandler("market",   self._cmd_market))
        self._app.add_handler(CommandHandler("settings", self._cmd_settings))
        self._app.add_handler(CallbackQueryHandler(self._handle_callback))

        # Retry connection up to 5 times before giving up
        for attempt in range(1, 6):
            try:
                await self._app.initialize()
                await self._app.start()
                await self._app.updater.start_polling(drop_pending_updates=True)  # type: ignore
                break
            except Exception as exc:
                log.warning(f"Telegram connect attempt {attempt}/5 failed: {exc}")
                if attempt == 5:
                    raise
                await asyncio.sleep(5 * attempt)

        # Start the outbound message sender coroutine
        asyncio.create_task(self._message_sender(), name="tg_sender")

        log.info("Telegram bot started — polling for commands")

    async def stop(self) -> None:
        if self._app:
            await self._app.updater.stop()  # type: ignore
            await self._app.stop()
            await self._app.shutdown()

    # ── Public: send a signal ─────────────────────────────────────────────

    async def send_signal(self, signal: ScalpSignal) -> None:
        """Queue a signal message for delivery (non-blocking for the scanner)."""
        if _is_duplicate(signal):
            log.debug(f"Duplicate signal suppressed: {signal.symbol}")
            return
        await self._message_queue.put(signal)

    # ── Outbound sender (rate-limit safe) ─────────────────────────────────

    async def _message_sender(self) -> None:
        """Process the outbound queue one message at a time."""
        while True:
            try:
                item = await self._message_queue.get()
                if isinstance(item, ScalpSignal):
                    await self._deliver_signal(item)
                elif isinstance(item, str):
                    await self._send_text(item)
                self._message_queue.task_done()
                await asyncio.sleep(0.3)  # Telegram rate-limit: ~30 msg/s
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.error(f"Message sender error: {exc}")
                await asyncio.sleep(1)

    async def _deliver_signal(self, signal: ScalpSignal) -> None:
        text    = format_signal_message(signal)
        keyboard = _signal_keyboard(signal)
        try:
            await self._app.bot.send_message(  # type: ignore
                chat_id    = settings.telegram_chat_id,
                text       = text,
                parse_mode = ParseMode.HTML,
                reply_markup = keyboard,
            )
            log.info(f"Signal sent to Telegram: {signal.symbol} ({signal.confidence:.1f}%)")
        except Exception as exc:
            log.error(f"Failed to send signal for {signal.symbol}: {exc}")

    async def _send_text(self, text: str, parse_mode: str = ParseMode.HTML) -> None:
        try:
            await self._app.bot.send_message(  # type: ignore
                chat_id    = settings.telegram_chat_id,
                text       = text,
                parse_mode = parse_mode,
            )
        except Exception as exc:
            log.error(f"Failed to send text: {exc}")

    # ── Command handlers ──────────────────────────────────────────────────

    async def _cmd_start(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        text = (
            "🤖 <b>Scalp Bot — AI Crypto Signal Engine</b>\n\n"
            "Welcome! I scan the top 100 USDT pairs 24/7 and deliver\n"
            "high-confidence scalp signals with multi-timeframe confirmation.\n\n"
            "📋 <b>Commands:</b>\n"
            "  /help      — Full command list\n"
            "  /status    — Bot health & active signals\n"
            "  /signals   — Recent signals\n"
            "  /topcoins  — Best-performing coins\n"
            "  /market    — BTC market condition\n"
            "  /settings  — Current configuration\n\n"
            "⚡ Signals are sent automatically — just wait!"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)  # type: ignore

    async def _cmd_help(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        text = (
            "📖 <b>Scalp Bot Help</b>\n\n"
            "<b>Signal Strategy:</b>\n"
            "  • EMA 20 / 50 / 200 trend filter\n"
            "  • RSI 14 rebound from 35–45 zone\n"
            "  • MACD bullish crossover\n"
            "  • Volume spike (RVOL ≥ 1.5×)\n"
            "  • Breakout confirmation\n"
            "  • Multi-timeframe: 1m / 5m / 15m\n\n"
            "<b>Confidence Threshold:</b>  ≥ 80%\n"
            "<b>Targets:</b>  TP1 +1% / TP2 +2%\n"
            "<b>Stop Loss:</b>  ATR-based dynamic\n\n"
            "<b>Commands:</b>\n"
            "  /start     — Welcome\n"
            "  /status    — System status\n"
            "  /signals   — Last 10 signals\n"
            "  /topcoins  — Win-rate leaderboard\n"
            "  /market    — BTC market data\n"
            "  /settings  — Config overview\n\n"
            "⚠️ <i>For educational purposes only. Not financial advice.</i>"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)  # type: ignore

    async def _cmd_status(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        stats = await db.get_stats()
        active = 0
        if self._scanner:
            active = self._scanner.active_signal_count

        btc_emoji = "🟢" if btc_cond.is_bullish else "🔴"
        text = (
            "🖥️ <b>Bot Status</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━\n"
            f"🏦 <b>Exchange:</b>  {settings.exchange_id.upper()}\n"
            f"⚡ <b>Active Signals:</b>  {active} / {settings.max_active_signals}\n"
            f"🔄 <b>Scan Interval:</b>  {settings.scan_interval}s\n"
            f"{btc_emoji} <b>BTC Trend:</b>  {'Bullish' if btc_cond.is_bullish else 'Bearish'}\n"
            f"📉 <b>BTC ATR%:</b>  {btc_cond.atr_pct:.2f}%\n\n"
            "📊 <b>Statistics:</b>\n"
            f"  Total Signals:   {stats['total_signals']}\n"
            f"  Closed Trades:   {stats['closed_trades']}\n"
            f"  Win Rate:        {stats['win_rate']}%\n"
            f"  TP2 Hits:        {stats['tp2_hits']}\n"
            f"  SL Hits:         {stats['sl_hits']}\n"
            f"  Total PnL:       {stats['total_pnl']:+.2f}%\n"
            f"  Avg Confidence:  {stats['avg_confidence']}%\n\n"
            f"📦 <b>Paper Trading:</b>  {'ON' if settings.paper_trading else 'OFF'}\n"
            f"🕐 <i>{utc_now().strftime('%Y-%m-%d %H:%M:%S UTC')}</i>"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)  # type: ignore

    async def _cmd_signals(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        signals = await db.get_recent_signals(limit=10)
        if not signals:
            await update.message.reply_text("No signals recorded yet.")  # type: ignore
            return

        lines = ["📋 <b>Recent Signals</b>\n"]
        for s in signals:
            outcome_emoji = {
                "TP2": "🏆", "TP1": "✅", "SL": "❌", "OPEN": "🔄", "EXPIRED": "⏰"
            }.get(s.get("outcome", "OPEN"), "❓")
            lines.append(
                f"{outcome_emoji} <code>{s['symbol']}</code>  "
                f"<b>{s['confidence']:.0f}%</b>  "
                f"<i>{s.get('outcome','OPEN')}</i>  "
                f"[{ts_to_str(s['sent_at'])[5:16]}]"
            )

        await update.message.reply_text(
            "\n".join(lines), parse_mode=ParseMode.HTML  # type: ignore
        )

    async def _cmd_topcoins(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        coins = await db.get_top_coins(limit=10)
        if not coins:
            await update.message.reply_text("Not enough data yet. Check back after a few signals!")  # type: ignore
            return

        lines = ["🏆 <b>Top Performing Coins</b>\n"]
        for i, c in enumerate(coins, 1):
            wr = c.get("win_rate", 0)
            pnl = c.get("total_pnl", 0)
            lines.append(
                f"{i}. <code>{c['symbol']}</code>  "
                f"WR: <b>{wr:.0f}%</b>  "
                f"PnL: <b>{pnl:+.2f}%</b>  "
                f"({c['signals']} signals)"
            )

        await update.message.reply_text(
            "\n".join(lines), parse_mode=ParseMode.HTML  # type: ignore
        )

    async def _cmd_market(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        btc_emoji = "🟢 Bullish" if btc_cond.is_bullish else "🔴 Bearish"
        rsi_status = "Overbought" if btc_cond.rsi > 70 else ("Oversold" if btc_cond.rsi < 30 else "Neutral")
        text = (
            "📊 <b>BTC Market Condition</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"Trend:     {btc_emoji}\n"
            f"ATR%:      {btc_cond.atr_pct:.2f}%\n"
            f"RSI:       {btc_cond.rsi:.1f}  ({rsi_status})\n"
            f"Score:     {btc_cond.trend_score * 100:.0f}/100\n\n"
            f"🕐 <i>{utc_now().strftime('%Y-%m-%d %H:%M:%S UTC')}</i>"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)  # type: ignore

    async def _cmd_settings(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        text = (
            "⚙️ <b>Current Settings</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"Exchange:         {settings.exchange_id.upper()}\n"
            f"Timeframes:       {settings.tf_entry} / {settings.tf_main} / {settings.tf_confirm}\n"
            f"Min Confidence:   {settings.min_confidence}%\n"
            f"Max Active:       {settings.max_active_signals}\n"
            f"Scan Interval:    {settings.scan_interval}s\n"
            f"Min Volume:       ${settings.min_volume_usd:,.0f}\n"
            f"Min RVOL:         {settings.min_rvol}×\n"
            f"TP1 / TP2:        +{settings.tp1_pct}% / +{settings.tp2_pct}%\n"
            f"ATR SL Mult:      {settings.atr_sl_mult}×\n"
            f"Min R/R:          1:{settings.min_rr_ratio}\n"
            f"Signal Cooldown:  {settings.signal_cooldown}s\n"
            f"Paper Trading:    {'ON' if settings.paper_trading else 'OFF'}\n"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)  # type: ignore

    # ── Callback query handler ────────────────────────────────────────────

    async def _handle_callback(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()  # type: ignore

        data   = query.data or ""          # type: ignore
        parts  = data.split(":", 1)
        action = parts[0]
        symbol = parts[1] if len(parts) > 1 else ""

        if action == "tp":
            await query.edit_message_text(  # type: ignore
                f"✅ <b>{symbol}</b> — TP Hit marked manually!",
                parse_mode=ParseMode.HTML,
            )
        elif action == "sl":
            await query.edit_message_text(  # type: ignore
                f"❌ <b>{symbol}</b> — SL Hit marked manually.",
                parse_mode=ParseMode.HTML,
            )
