"""
main.py — Application entry point for the Scalp Bot.

Wires together:
  - Configuration validation
  - Database initialisation
  - Telegram bot
  - Market scanner
  - Graceful shutdown on SIGINT / SIGTERM
"""

from __future__ import annotations

import asyncio
import os
import signal
import sys

# Ensure project root is on the path when running as `python -m bot.main`
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.config import settings
from bot.database import db
from bot.scanner import Scanner
from bot.strategies import ScalpSignal
from bot.telegram_bot import TelegramBot
from bot.utils import get_logger

log = get_logger("main")


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

class ScalpBotApp:
    """Top-level application coordinator."""

    def __init__(self) -> None:
        self.tg_bot: TelegramBot = TelegramBot()
        self.scanner: Scanner    = Scanner(signal_callback=self._on_signal)
        self._shutdown_event     = asyncio.Event()

    # ── Signal callback wired to scanner ──────────────────────────────────

    async def _on_signal(self, signal: ScalpSignal) -> None:
        """Called by Scanner for every qualifying scalp signal."""
        await self.tg_bot.send_signal(signal)

    # ── Lifecycle ─────────────────────────────────────────────────────────

    async def start(self) -> None:
        log.info("=" * 60)
        log.info("  🚀  SCALP BOT — AI Crypto Signal Engine")
        log.info(f"  Exchange : {settings.exchange_id.upper()}")
        log.info(f"  Min Conf : {settings.min_confidence}%")
        log.info(f"  Timeframes: {settings.tf_entry} / {settings.tf_main} / {settings.tf_confirm}")
        log.info(f"  Paper Trading: {'ON' if settings.paper_trading else 'OFF'}")
        log.info("=" * 60)

        # Validate configuration
        try:
            settings.validate()
        except ValueError as exc:
            log.critical(f"Configuration error: {exc}")
            sys.exit(1)

        # Initialise database
        db.connect()

        # Start Telegram bot
        await self.tg_bot.start(scanner_ref=self.scanner)

        # Run scanner in its own task
        scanner_task = asyncio.create_task(
            self.scanner.start(), name="scanner"
        )

        # Register OS-level signal handlers for graceful shutdown
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._request_shutdown)
            except NotImplementedError:
                # Windows doesn't support add_signal_handler for all signals
                pass

        log.info("Bot is running. Press Ctrl+C to stop.")

        # Wait until shutdown is requested
        await self._shutdown_event.wait()

        log.info("Shutdown signal received — stopping…")
        scanner_task.cancel()
        try:
            await scanner_task
        except asyncio.CancelledError:
            pass

        await self.scanner.stop()
        await self.tg_bot.stop()
        db.close()

        log.info("Scalp Bot stopped cleanly. Goodbye! 👋")

    def _request_shutdown(self) -> None:
        self._shutdown_event.set()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def _main() -> None:
    # Create required directories
    os.makedirs("data", exist_ok=True)
    os.makedirs("logs", exist_ok=True)

    app = ScalpBotApp()
    try:
        await app.start()
    except KeyboardInterrupt:
        log.info("KeyboardInterrupt received — shutting down")


def main() -> None:
    """Synchronous entry point used by the CLI / Docker CMD."""
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
