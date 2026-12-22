#!/usr/bin/env bash
set -e

export PATH="$HOME/.local/bin:$PATH"
ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Clear any stale backend process on port 8765
fuser -k 8765/tcp 2>/dev/null || true

echo "[MyDive] Starting Python backend..."
(cd "$ROOT_DIR/backend" && exec uv run python main.py) &
BACKEND_PID=$!

cleanup() {
  echo "[MyDive] Stopping backend (PID $BACKEND_PID)..."
  kill "$BACKEND_PID" 2>/dev/null || true
  fuser -k 8765/tcp 2>/dev/null || true
}
trap cleanup EXIT INT TERM

sleep 1
echo "[MyDive] Starting Tauri overlay..."
cd "$ROOT_DIR/frontend"
GDK_BACKEND=x11 npm run tauri dev
