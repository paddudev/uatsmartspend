#!/usr/bin/env bash
# Update the server to the latest code. Run as the smartspend user (needs sudo for systemctl):
#   /opt/smartspend/deploy/deploy.sh
set -euo pipefail

APP=/opt/smartspend
cd "$APP"

set -a; . "$APP/.env"; set +a
: "${PUBLIC_ORIGIN:?Set PUBLIC_ORIGIN (e.g. https://203-0-113-5.sslip.io) in $APP/.env}"

echo "==> Pulling code"
git pull --ff-only

echo "==> Python dependencies"
venv/bin/pip install -q -r requirements.txt

echo "==> Database migrations"
venv/bin/alembic upgrade head

echo "==> Building frontend"
(cd frontend && npm ci --no-audit --no-fund && VITE_API_BASE_URL="$PUBLIC_ORIGIN" npm run build)

echo "==> Restarting services"
sudo systemctl restart smartspend-api smartspend-worker
sleep 3
systemctl --no-pager --lines=0 status smartspend-api smartspend-worker
echo "Deployed $(git rev-parse --short HEAD)"
