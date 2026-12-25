#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

VENV_DIR=".venv"
PYTHON="${VENV_DIR}/bin/python"
PIP="${VENV_DIR}/bin/pip"

# ── Create venv if missing ────────────────────────────────────────────────────
if [ ! -d "$VENV_DIR" ]; then
  echo "Creating virtual environment..."
  python3 -m venv "$VENV_DIR"
fi

# ── Install/upgrade deps ─────────────────────────────────────────────────────
echo "Installing dependencies..."
"$PIP" install --quiet --upgrade pip
"$PIP" install --quiet -r requirements.txt

# ── Install Playwright browsers if playwright is installed ───────────────────
if "$PYTHON" -c "import playwright" 2>/dev/null; then
  echo "Installing Playwright browsers..."
  "$PYTHON" -m playwright install chromium --quiet 2>/dev/null || "$PYTHON" -m playwright install chromium
fi

# ── Create .env from example if missing ───────────────────────────────────────
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example — edit it with your credentials."
fi

# ── Ensure data directory exists ──────────────────────────────────────────────
mkdir -p data

# ── Source .env for config ────────────────────────────────────────────────────
set -a; source .env 2>/dev/null; set +a

# ── Run ───────────────────────────────────────────────────────────────────────
echo "Starting Webtron on http://${HOST:-0.0.0.0}:${PORT:-8000}"
exec "$PYTHON" -m uvicorn api:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}" --reload
