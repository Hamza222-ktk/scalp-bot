# ══════════════════════════════════════════════════════════
#  Scalp Bot — Dockerfile
# ══════════════════════════════════════════════════════════

FROM python:3.11-slim

# Metadata
LABEL maintainer="ScalpBot"
LABEL description="AI-powered Telegram crypto scalping signal bot"

# Set working directory
WORKDIR /app

# Install system dependencies (needed for some Python wheels)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy and install Python dependencies first (layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Copy project source
COPY . .

# Create required directories
RUN mkdir -p data logs

# Run as non-root user for security
RUN useradd -m -u 1000 botuser && chown -R botuser:botuser /app
USER botuser

# Health check
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import sqlite3; sqlite3.connect('data/scalp_bot.db').close()" || exit 1

# Entry point
CMD ["python", "-m", "bot.main"]
