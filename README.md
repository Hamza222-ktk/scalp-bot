# 🚀 Scalp Bot — AI-Powered Telegram Crypto Signal Engine

[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Telegram](https://img.shields.io/badge/Telegram-Bot-blue.svg)](https://core.telegram.org/bots)

An advanced, production-grade AI-powered scalp signal bot for **SPOT crypto trading** that continuously scans 100+ USDT pairs across multiple exchanges and delivers high-confidence trading signals directly to Telegram.

---

## ✨ Features

| Feature | Details |
|---|---|
| **Multi-Exchange** | Binance, Bybit, KuCoin, BingX, OKX |
| **Multi-Timeframe** | 1m entry / 5m main / 15m confirmation |
| **AI Confidence Score** | 7-component scoring system (1–100) |
| **Min Confidence** | Only signals ≥ 80% are sent |
| **Take Profits** | TP1 +1% / TP2 +2% |
| **Dynamic Stop Loss** | ATR-based + support level |
| **Paper Trading** | Built-in paper trade simulator |
| **SQLite Database** | Full signal history + win/loss stats |
| **Telegram Commands** | `/start /help /status /signals /topcoins /market /settings` |
| **BTC Filter** | Blocks all signals when BTC trend is bearish |
| **Whale Detection** | Flags unusual volume spikes |
| **False Breakout Guard** | Filters failed breakout attempts |
| **Cooldown System** | Prevents overtrading & duplicate signals |

---

## 📊 Signal Strategy

### Indicators Used
- **EMA 20 / 50 / 200** — Trend alignment
- **RSI 14** — Momentum & divergence (rebound from 35–45 zone)
- **MACD (12/26/9)** — Crossover + histogram confirmation
- **ATR 14** — Dynamic stop-loss
- **Bollinger Bands** — Volatility context
- **Relative Volume (RVOL)** — Volume spike detection (≥ 1.5×)

### Signal Conditions (ALL must align)
1. Price above EMA 200
2. EMA 20 > EMA 50 (bullish alignment)
3. Higher highs + higher lows (market structure)
4. RSI rebounding from 35–45 zone (not overbought)
5. MACD bullish crossover + histogram positive
6. Volume spike ≥ 1.5× average
7. Breakout / bull flag / support bounce confirmed
8. BTC trend bullish
9. Minimum 3 of 5 primary signals passing

### AI Confidence Score Breakdown

| Component | Max Points |
|---|---|
| Trend (EMA + structure) | 20 |
| RSI quality | 15 |
| MACD momentum | 15 |
| Volume strength | 15 |
| Breakout quality | 15 |
| BTC market condition | 10 |
| Multi-timeframe alignment | 10 |
| **Total** | **100** |

---

## 📱 Signal Format

```
🚀 HIGH QUALITY SCALP SIGNAL
━━━━━━━━━━━━━━━━━━━━━━━━

💰 Coin:  SOL/USDT
🏦 Exchange:  BINANCE
📈 Direction:  LONG

━━━━━━━━━━━━━━━━━━━━━━━━
📍 Entry Zone:
   172.40  —  173.10

🎯 Targets:
   TP1: 174.80  (+1.00%)
   TP2: 176.50  (+2.00%)

🛑 Stop Loss:
   170.90  (-1.20%)

━━━━━━━━━━━━━━━━━━━━━━━━
📊 Confirmations:
  ✅ EMA Bullish Trend
  ✅ RSI Rebound
  ✅ MACD Cross
  ✅ Volume Spike
  ✅ Breakout Confirmed

🔥 Confidence Score:
   [████████░░]  92.0%

━━━━━━━━━━━━━━━━━━━━━━━━
⏰ Timeframe:  5m Scalping
🟢 Risk Level:  Low
📐 R/R Ratio:  1:1.7
📉 RSI:  42.3   📦 RVOL:  2.18x
```

---

## 🗂️ Project Structure

```
scalp/
│
├── bot/
│   ├── __init__.py          # Package marker
│   ├── main.py              # Entry point — wires everything together
│   ├── config.py            # All settings loaded from .env
│   ├── scanner.py           # Market scanner loop + exchange factory
│   ├── indicators.py        # Technical indicator calculations
│   ├── strategies.py        # Signal logic + AI confidence scoring
│   ├── telegram_bot.py      # Telegram commands + signal formatter
│   ├── database.py          # SQLite persistence layer
│   ├── websocket_manager.py # Real-time WS candle streaming
│   └── utils.py             # Logging, cooldown, helpers
│
├── data/                    # SQLite database (auto-created)
├── logs/                    # Log files (auto-created)
│
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── .gitignore
└── README.md
```

---

## ⚡ Quick Start

### Prerequisites
- Python 3.11+
- A Telegram bot token (from [@BotFather](https://t.me/botfather))
- Your Telegram chat ID (from [@userinfobot](https://t.me/userinfobot))

### 1. Clone / Download

```bash
# If using git:
git clone <your-repo-url>
cd scalp

# Or just navigate to the folder you created
cd path/to/scalp
```

### 2. Create Virtual Environment

```bash
python -m venv venv

# Windows:
venv\Scripts\activate

# macOS / Linux:
source venv/bin/activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure Environment

```bash
# Copy the example file
cp .env.example .env

# Edit .env with your values:
TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrSTUvwxYZ
TELEGRAM_CHAT_ID=-1001234567890
EXCHANGE_ID=binance
MIN_CONFIDENCE=80
```

### 5. Run the Bot

```bash
python -m bot.main
```

---

## 🤖 Telegram Bot Setup

### Step 1 — Create a Bot
1. Open Telegram and search for **@BotFather**
2. Send `/newbot`
3. Follow the prompts to name your bot
4. Copy the **API token** → paste into `.env` as `TELEGRAM_BOT_TOKEN`

### Step 2 — Get Your Chat ID
1. Search for **@userinfobot** on Telegram
2. Send `/start`
3. Copy your **Chat ID** → paste into `.env` as `TELEGRAM_CHAT_ID`

> **For a group/channel:** Add your bot to the group, then use a negative chat ID like `-1001234567890`

### Step 3 — Start the Bot
Send `/start` to your bot on Telegram after launching it.

---

## 🐳 Docker Deployment

### Build & Run

```bash
# Copy and configure environment
cp .env.example .env
# Edit .env with your credentials

# Build and start
docker compose up -d

# View logs
docker compose logs -f scalp-bot

# Stop
docker compose down
```

### Rebuild after code changes

```bash
docker compose up -d --build
```

---

## ☁️ Cloud Deployment

### Railway

1. Push your code to a GitHub repository
2. Go to [railway.app](https://railway.app) → **New Project** → **Deploy from GitHub repo**
3. Add environment variables in the Railway dashboard (copy from `.env.example`)
4. Railway auto-deploys on every push

> **Note:** Set `DB_PATH=/app/data/scalp_bot.db` and mount a volume at `/app/data` in Railway settings.

---

### Render

1. Go to [render.com](https://render.com) → **New** → **Background Worker**
2. Connect your GitHub repository
3. Set **Build Command:** `pip install -r requirements.txt`
4. Set **Start Command:** `python -m bot.main`
5. Add all environment variables from `.env.example` in the Render dashboard
6. Deploy

---

### Ubuntu VPS (Recommended)

```bash
# 1. Update system
sudo apt update && sudo apt upgrade -y

# 2. Install Python 3.11
sudo apt install -y python3.11 python3.11-venv python3-pip git

# 3. Clone repo
git clone <your-repo> /opt/scalp-bot
cd /opt/scalp-bot

# 4. Create virtual environment
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 5. Configure
cp .env.example .env
nano .env   # fill in your values

# 6. Create systemd service for auto-restart
sudo tee /etc/systemd/system/scalp-bot.service > /dev/null <<EOF
[Unit]
Description=Scalp Bot — AI Crypto Signal Engine
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/scalp-bot
ExecStart=/opt/scalp-bot/venv/bin/python -m bot.main
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

# 7. Enable and start
sudo systemctl daemon-reload
sudo systemctl enable scalp-bot
sudo systemctl start scalp-bot

# 8. View logs
sudo journalctl -u scalp-bot -f
```

---

## ⚙️ Configuration Reference

| Variable | Default | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | *(required)* | Bot token from BotFather |
| `TELEGRAM_CHAT_ID` | *(required)* | Your Telegram chat ID |
| `EXCHANGE_ID` | `binance` | Exchange to use |
| `SCAN_INTERVAL` | `30` | Seconds between scans |
| `TOP_COINS_LIMIT` | `100` | Top N coins to scan |
| `MIN_VOLUME` | `5000000` | Min 24h USD volume |
| `MIN_CONFIDENCE` | `80` | Min AI confidence (0–100) |
| `MAX_ACTIVE_SIGNALS` | `2` | Max concurrent signals |
| `MIN_RR_RATIO` | `2.0` | Min Risk/Reward ratio |
| `MIN_RVOL` | `1.5` | Min Relative Volume |
| `TP1_PCT` | `1.0` | Take Profit 1 (%) |
| `TP2_PCT` | `2.0` | Take Profit 2 (%) |
| `ATR_SL_MULT` | `1.2` | ATR stop-loss multiplier |
| `SIGNAL_COOLDOWN` | `300` | Seconds before re-signalling same coin |
| `FAILED_TRADE_COOLDOWN` | `600` | Extra cooldown after SL hit |
| `BTC_MAX_ATR_PCT` | `3.0` | Max BTC ATR% before blocking signals |
| `MAX_SPREAD_PCT` | `0.15` | Max allowed spread % |
| `TF_ENTRY` | `1m` | Entry timing timeframe |
| `TF_MAIN` | `5m` | Primary signal timeframe |
| `TF_CONFIRM` | `15m` | Trend confirmation timeframe |
| `RSI_OVERSOLD_MIN` | `35.0` | RSI rebound zone min |
| `RSI_OVERSOLD_MAX` | `45.0` | RSI rebound zone max |
| `RSI_OVERBOUGHT` | `70.0` | RSI overbought threshold |
| `LOG_LEVEL` | `INFO` | Logging level |
| `PAPER_TRADING` | `true` | Enable paper trade simulation |

---

## 📊 Telegram Commands

| Command | Description |
|---|---|
| `/start` | Welcome message & quick intro |
| `/help` | Full command list & strategy overview |
| `/status` | Bot health, active signals, win-rate stats |
| `/signals` | Last 10 signals with outcomes |
| `/topcoins` | Win-rate leaderboard from database |
| `/market` | Live BTC market condition |
| `/settings` | Current configuration overview |

---

## 🗄️ Database Schema

The bot uses SQLite at `data/scalp_bot.db` with these tables:

| Table | Purpose |
|---|---|
| `signals` | Every signal sent (symbol, prices, confidence, outcome) |
| `paper_trades` | Paper trade P&L tracking |
| `coin_stats` | Per-coin win/loss/PnL aggregates |
| `scan_sessions` | Metadata for each scan cycle |

View the database:
```bash
sqlite3 data/scalp_bot.db
.tables
SELECT symbol, confidence, outcome FROM signals ORDER BY sent_at DESC LIMIT 20;
```

---

## 🔧 Troubleshooting

### Bot starts but no signals appear
- Lower `MIN_CONFIDENCE` temporarily (try 70) to verify the system is working
- Check that `EXCHANGE_ID` is correct
- Verify `BTC_MAX_ATR_PCT` isn't too low (BTC might be volatile)
- Check logs: `tail -f logs/scanner.log`

### "TELEGRAM_BOT_TOKEN is not set" error
- Ensure `.env` file exists in the project root (not `.env.example`)
- Ensure there are no extra spaces or quotes around the token value

### Exchange connection errors
- Check your internet connection
- Some exchanges may be geo-blocked in your region — use a VPS in an allowed country
- Increase `SCAN_INTERVAL` if you hit rate limits

### Import errors / ModuleNotFoundError
- Ensure your virtual environment is activated
- Run `pip install -r requirements.txt` again
- Make sure you are running from the project root: `python -m bot.main`

### High memory usage
- Reduce `TOP_COINS_LIMIT` (e.g. 50 instead of 100)
- Increase `SCAN_INTERVAL` (e.g. 60)

---

## 🚀 Adding a New Exchange

1. Open `bot/scanner.py`
2. Add the exchange to `EXCHANGE_CLASSES`:
   ```python
   EXCHANGE_CLASSES: Dict[str, type] = {
       "binance": ccxt.binance,
       "bybit":   ccxt.bybit,
       "kucoin":  ccxt.kucoin,
       "bingx":   ccxt.bingx,
       "okx":     ccxt.okx,
       "gate":    ccxt.gate,      # ← add here
   }
   ```
3. Add it to `supported_exchanges` in `bot/config.py`
4. Set `EXCHANGE_ID=gate` in your `.env`

---

## 🔮 Future Improvements

- [ ] Chart screenshot generation (mplfinance + Pillow)
- [ ] Live web dashboard (FastAPI + WebSocket)
- [ ] Voice alerts via gTTS
- [ ] Mobile push notifications (Pushover / Pushbullet)
- [ ] Multi-exchange simultaneous scanning
- [ ] AI/ML model for signal classification (scikit-learn / PyTorch)
- [ ] Futures / margin mode (optional toggle)
- [ ] Auto trade execution (requires API key + CCXT order placement)
- [ ] Backtesting module with historical data
- [ ] Discord integration

---

## ⚠️ Disclaimer

This bot generates **educational trading signals** only. It is **not financial advice**.

- Never risk more than you can afford to lose
- Always do your own research (DYOR)
- Past signal performance does not guarantee future results
- Crypto markets are highly volatile and unpredictable
- The authors are not responsible for any financial losses

---

## 📄 License

MIT License — free to use, modify and distribute.
