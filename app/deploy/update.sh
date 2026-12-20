#!/usr/bin/env bash
# Pull the latest code from GitHub and restart. Run from inside the repo:
#   bash deploy/update.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"
git pull
"$APP_DIR/.venv/bin/pip" install -r requirements.txt
sudo systemctl restart lucky-bus
sleep 3
sudo systemctl --no-pager status lucky-bus | head -n 5
