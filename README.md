# MyDive

A fast, zero-cost, open-source computer-use assistant powered by local LLMs (Ollama), Chrome DevTools Protocol (CDP), Linux accessibility trees (AT-SPI2), and a transparent Tauri v2 desktop overlay.

## Requirements (Ubuntu 22.04+)
- Node.js (v20+ LTS) & Rust (`rustup`)
- Python & `uv` (`curl -LsSf https://astral.sh/uv/install.sh | sh`)
- Google Chrome (or Chromium)
- [Ollama](https://ollama.com/) with a local model (default: `ollama pull gemma4:latest`)
- System packages:
```bash
sudo apt update && sudo apt install -y \
  libwebkit2gtk-4.1-dev build-essential curl wget file libxdo-dev \
  libssl-dev libayatana-appindicator3-dev librsvg2-dev \
  gir1.2-atspi-2.0 at-spi2-core libgirepository1.0-dev libcairo2-dev pkg-config
gsettings set org.gnome.desktop.interface toolkit-accessibility true
```

## Quick Install & Run
```bash
git clone https://github.com/joel-3-141/Mydive.git
cd Mydive
(cd frontend && npm install)
(cd backend && uv sync)
./start.sh
```
*(Optional: override the Ollama model with `MYDIVE_MODEL=qwen2.5:7b ./start.sh`. For pixel-aligned AT-SPI2 overlay boxes on GTK apps, use an **Ubuntu on Xorg** session.)*

## Features & Commands
- **Multi-step local agent:** Chains up to 10 steps across Chrome (CDP DOM scanning, clicks, typing, scrolling, page-text reading) and native Ubuntu apps (AT-SPI2 + OS launchers).
- **Guide vs. Act modes:** Toggle directly in the floating pill—**Guide** previews each step with a clickable **Go** button (or press Enter); **Act** runs multi-step chains automatically.
- **Instant Stop:** Cancels any running multi-step loop and clears the overlay immediately.
- **Manual tools:** `apps`, `scan [app]`, `find <text>`, `click <id>`, `clear`.
