# Deployment Guide — Investment OS (Phase 8 Playbook)

## 1. Hybrid Model: Stay Local Today, Switch to 24/7 Cloud Anytime

- **Local MacBook (Active Today):** Runs via plain `docker compose up -d`. Zero monthly VPS cost while you test and iterate.
- **Cloud VPS (24/7 Switch-On Anytime):** Runs via `docker-compose.yml` + `docker-compose.prod.yml` (log rotation, memory limits for 4 GB RAM, Redis AOF persistence, persistent Beat schedule, API healthcheck). **Never requires your MacBook to be switched on.**

> **Important Rule When Switching:** Never run the local `bot` container and the cloud `bot` container simultaneously with the same `TELEGRAM_BOT_TOKEN` (Telegram allows only one `getUpdates` poller per token). Stop local `docker compose down` right before starting the cloud VPS.

---

## 2. Recommended Economical Cloud Hosting

| Provider | Spec | Est. Cost | Notes |
| :--- | :--- | :--- | :--- |
| **Hetzner Cloud CX22** *(Recommended)* | 2 vCPU, 4 GB RAM, 40 GB SSD | **~\$5–7 / mo** | Best value; runs all 6 containers comfortably (~1.5 GB RAM used) |
| **DigitalOcean Droplet / AWS Lightsail** | 2 vCPU, 4 GB RAM | **\$20–24 / mo** | Easy UI snapshots |

---

## 3. 10-Minute Cloud Launch Playbook (When You're Ready)

### Step 1 — Provision Ubuntu 24.04 VPS & Harden Firewall
```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2 age curl ufw
sudo ufw allow OpenSSH
sudo ufw enable
```
*(No public web port needed — FastAPI binds to `127.0.0.1:8000` only, and Telegram uses outbound HTTPS polling.)*

### Step 2 — Copy Project & `.env` Securely
```bash
# On the VPS
git clone <your-private-repo-url> ~/investment_os
# From your MacBook, copy your real .env securely (never commit .env to Git!)
scp /Users/himanshugarg/projects/investment_os/.env user@YOUR_VPS_IP:~/investment_os/.env
ssh user@YOUR_VPS_IP "chmod 600 ~/investment_os/.env"
```

### Step 3 — Stop Local Bot & Launch Cloud 24/7
```bash
# On your MacBook (stop local poller first!)
docker compose down

# On the VPS
cd ~/investment_os
./scripts/deploy_vps.sh
```

### Step 4 — Optional: Migrate Your Existing Local PostgreSQL Data
To carry over all imported trades, holdings, watchlist, and confirmed splits from your MacBook:
```bash
# On MacBook (while postgres is up)
docker compose exec -T postgres pg_dump -U investment_os -d investment_os -Fc > local_snapshot.dump
scp local_snapshot.dump user@YOUR_VPS_IP:~/local_snapshot.dump

# On VPS
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  pg_restore -U investment_os -d investment_os --clean --if-exists < ~/local_snapshot.dump
rm ~/local_snapshot.dump
```

### Step 5 — Enable Automated Encrypted Daily Backups & 5-Min Health Alerts
Generate an `age` keypair once on the VPS (`age-keygen -o ~/.age-key.txt`, save the private key safely offline!) and add to `crontab -e`:
```cron
# Every 5 minutes: alert Telegram if API/Postgres/Redis goes down
*/5 * * * * /home/user/investment_os/scripts/healthcheck_alert.sh

# Daily at 02:30 UTC: encrypted PostgreSQL dump
30 2 * * * AGE_RECIPIENT=age1YOUR_PUBLIC_KEY /home/user/investment_os/scripts/backup_postgres.sh
```

### Step 6 — Verify Acceptance Criterion #20
1. Close / power off your MacBook completely.
2. Send `/portfolio` and `/review` from Telegram on your phone.
3. Confirm immediate response and next-morning 8:30 AM IST Daily Report delivery.

---

## 4. Disaster Recovery Drill
To restore from any encrypted `.dump.age` backup:
```bash
AGE_IDENTITY_FILE=~/.age-key.txt ./scripts/restore_postgres.sh /var/backups/investment_os/investment_os_YYYYMMDD.dump.age --confirm
```
