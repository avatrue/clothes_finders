#!/bin/zsh
set -euo pipefail

PROJECT_DIR="/Users/mingi/Documents/clothes_finders"
VENV_UVICORN="$PROJECT_DIR/.venv/bin/uvicorn"
LOG_DIR="$PROJECT_DIR/data/logs"

mkdir -p "$LOG_DIR"
cd "$PROJECT_DIR"

exec /usr/bin/caffeinate -dimsu "$VENV_UVICORN" app.main:app --host 127.0.0.1 --port 8000
