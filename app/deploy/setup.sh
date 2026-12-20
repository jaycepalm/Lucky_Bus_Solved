#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu EC2 instance. Run from inside the cloned repo:
#   bash deploy/setup.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_USER="$(whoami)"
echo "Setting up Lucky Bus in $APP_DIR as $APP_USER"

# 1. System packages
sudo apt-get update -y
sudo apt-get install -y python3-venv python3-pip nginx

# 2. Small instances (1 GB RAM) need swap so pip can install xgboost
if [ "$(free -m | awk '/Mem:/ {print $2}')" -lt 2000 ] && ! swapon --show | grep -q swapfile; then
    sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile
    sudo mkswap /swapfile && sudo swapon /swapfile
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

# 3. Python environment
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

# 4. Secret: CARTO key goes in .env (git-ignored, readable only by you)
if [ ! -f "$APP_DIR/.env" ]; then
    read -rsp "Paste your CARTO key (input hidden, Enter to skip): " KEY; echo
    printf 'CARTO_KEY=%s\n' "$KEY" > "$APP_DIR/.env"
    chmod 600 "$APP_DIR/.env"
fi

# 5. Run the app as a service (starts on boot, restarts if it crashes)
sudo tee /etc/systemd/system/lucky-bus.service >/dev/null <<EOF
[Unit]
Description=Lucky Bus, Solved.
After=network-online.target
Wants=network-online.target

[Service]
User=$APP_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/gunicorn wsgi:app --workers 1 --threads 8 --timeout 120 --bind 127.0.0.1:8000
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# 6. nginx in front (port 80 -> the app)
sudo tee /etc/nginx/sites-available/lucky-bus >/dev/null <<'EOF'
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;

    gzip on;
    gzip_types application/json application/javascript text/css;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
EOF
sudo ln -sf /etc/nginx/sites-available/lucky-bus /etc/nginx/sites-enabled/lucky-bus
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx

sudo systemctl daemon-reload
sudo systemctl enable --now lucky-bus
sleep 3
sudo systemctl --no-pager status lucky-bus | head -n 5
echo
echo "Done. Open http://$(curl -s https://checkip.amazonaws.com || echo YOUR-EC2-IP)/"
