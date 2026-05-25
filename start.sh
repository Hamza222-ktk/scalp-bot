#!/usr/bin/env bash
# Render.com startup script
set -e

echo "=== Scalp Bot Startup ==="
echo "Creating required directories..."
mkdir -p data logs

echo "Starting bot..."
exec python -m bot.main
