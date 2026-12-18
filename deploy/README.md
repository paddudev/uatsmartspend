# Deploying SmartSpend on an Ubuntu 24.04 server

One VM (8 GB RAM, 2+ vCPU, 40 GB+ disk) runs everything:

```
browser ──HTTPS──> Nginx ──/──────> frontend/dist (static React build)
                         └─/api/──> uvicorn :8000 (smartspend-api) ──> PostgreSQL (localhost)
                                    markets worker (smartspend-worker) ──┘
```

**HTTPS is required, even without a domain.** The login form encrypts credentials with the
browser's `crypto.subtle` API, which only works on HTTPS pages (or localhost). Until a domain
exists, use the free hostname `<ip-with-dashes>.sslip.io`, which resolves to the server's IP,
and get a Let's Encrypt certificate for it. For IP `203.0.113.5` the host is `203-0-113-5.sslip.io`.

Below, `HOST` stands for that hostname. Commands marked *(PC)* run on the Windows PC; all others run on the server.

## 1. Provision the server
1. Create the VM and give it a static (elastic) IP. In the cloud firewall, open only ports 22, 80 and 443.
2. Log in as root (or the default sudo user), then:
   ```bash
   adduser smartspend && usermod -aG sudo smartspend
   rsync -a ~/.ssh /home/smartspend/ && chown -R smartspend: /home/smartspend/.ssh
   # in /etc/ssh/sshd_config: PasswordAuthentication no, PermitRootLogin no  -> systemctl restart ssh
   timedatectl set-timezone Asia/Kolkata
   apt update && apt -y upgrade && apt -y install unattended-upgrades ufw
   ufw allow OpenSSH && ufw allow 'Nginx Full' && ufw --force enable   # run after nginx is installed (step 2)
   fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
   echo '/swapfile none swap sw 0 0' >> /etc/fstab
   ```

## 2. Install system packages
```bash
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt -y install python3.14 python3.14-venv python3.14-dev build-essential git \
    postgresql nginx certbot python3-certbot-nginx tesseract-ocr poppler-utils
curl -fsSL https://deb.nodesource.com/setup_24.x | sudo -E bash - && sudo apt -y install nodejs
```
Python 3.14 matches the version the pinned requirements were tested on. Node is needed only to build the frontend.

## 3. Database
```bash
sudo -u postgres createuser -P smartspend        # choose a strong password
sudo -u postgres createdb -O smartspend smartspend
```
To bring the existing data over:
```bash
pg_dump -Fc -U postgres smartspend > smartspend.dump                 # (PC)
scp smartspend.dump smartspend@HOST:/tmp/                            # (PC)
pg_restore --no-owner --role=smartspend -h localhost -U smartspend -d smartspend /tmp/smartspend.dump
rm /tmp/smartspend.dump
```

## 4. Code, environment and secrets
```bash
sudo mkdir -p /opt/smartspend && sudo chown smartspend: /opt/smartspend
git clone https://github.com/paddudev/uatsmartspend.git /opt/smartspend   # private repo: use a deploy key or token
cd /opt/smartspend
python3.14 -m venv venv && venv/bin/pip install -r requirements.txt
mkdir -p keys models data/market_cache && chmod 700 keys
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out keys/login_private.pem && chmod 600 keys/login_private.pem
```
Create `/opt/smartspend/.env` and run `chmod 600 .env`:
```
APP_ENV=production
DATABASE_URL=postgresql://smartspend:<password>@localhost:5432/smartspend
SESSION_SECRET=<output of: python3.14 -c "import secrets; print(secrets.token_urlsafe(48))">
ALLOWED_ORIGINS=https://HOST
PUBLIC_ORIGIN=https://HOST
RSA_PRIVATE_KEY_PATH=/opt/smartspend/keys/login_private.pem
```
Copy the trained models; they are not in git. The market cache is optional, because the worker rebuilds it:
```bash
scp models/*.joblib smartspend@HOST:/opt/smartspend/models/          # (PC)
```
Then bring the schema up to date: `set -a; . ./.env; set +a; venv/bin/alembic upgrade head`.

## 5. Frontend build
```bash
cd /opt/smartspend/frontend && npm ci && VITE_API_BASE_URL=https://HOST npm run build
```

## 6. Services
```bash
sudo cp /opt/smartspend/deploy/smartspend-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now smartspend-api smartspend-worker
```
Run only **one** markets worker anywhere. Stop the copy on the PC.

## 7. Nginx and HTTPS
```bash
sudo sed "s/SERVER_NAME/HOST/" /opt/smartspend/deploy/nginx-smartspend.conf | sudo tee /etc/nginx/sites-available/smartspend
sudo ln -s /etc/nginx/sites-available/smartspend /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo chmod o+x /opt/smartspend /opt/smartspend/frontend     # let nginx (www-data) reach dist/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d HOST --redirect -m you@example.com --agree-tos
```
certbot installs a renewal timer. Check it with `sudo certbot renew --dry-run`.

## 8. Backups
```bash
sudo mkdir -p /var/backups/smartspend && sudo chown postgres: /var/backups/smartspend
chmod +x /opt/smartspend/deploy/*.sh && sudo chmod o+x /opt/smartspend/deploy
echo '0 2 * * * postgres /opt/smartspend/deploy/backup-db.sh' | sudo tee /etc/cron.d/smartspend-backup
```
This keeps 14 days of backups. Copy them off the server regularly, or enable cloud snapshots.

## Updating later
Push to the repo, then on the server run `/opt/smartspend/deploy/deploy.sh`. It pulls the code, installs the requirements, runs the migrations, rebuilds the frontend and restarts both services.

## Checks
- Run `systemctl status smartspend-api smartspend-worker`. Both should be active.
- `curl -I https://HOST/` should return 200. `curl -o /dev/null -w '%{http_code}' https://HOST/users` should return 404, because real routes are hidden in production.
- In the browser, log in, add a transaction, upload a bill PDF (this tests OCR), open Markets → Trade Signals and ask Cody a question.
- Press Refresh on the Hourly tab. Within a minute, the newest `market_jobs` row should be `scan_hourly done`:
  `sudo -u postgres psql smartspend -c "select job,status,created_at from market_jobs order by id desc limit 5"`
- Reboot the server and confirm both services come back and the next :20 scan runs.
- Logs: `journalctl -u smartspend-api -u smartspend-worker -f`.

## When a domain is ready
Point an A record at the IP and add the domain to `server_name`. Then run
`sudo certbot --nginx -d yourdomain --redirect`, set `ALLOWED_ORIGINS` and `PUBLIC_ORIGIN` to the
new origin, and run `deploy/deploy.sh`.
