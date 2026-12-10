# Hosting the bot

A Discord bot connects **outbound** to Discord's gateway and keeps that socket
open. That has two consequences:

* it needs a process that stays alive 24/7 — a static host, GitHub Pages or a
  serverless function will not work;
* it needs **no open port**, no domain and no HTTPS certificate.

Everything below assumes the repository is at
`https://github.com/SkidderiumX/Ryause-Discord-Bot` and the secrets live in
environment variables (never in git).

| Where | Cost | Setup | Good for |
| --- | --- | --- | --- |
| Your PC | free | 5 min | testing, a bot that is online while you are |
| Railway | trial credit, then a small monthly plan | 5 min | zero-ops deploys straight from GitHub |
| Cheap VPS (Hetzner, Contabo…) | ~€4/month | 20 min | the usual pick: always on, full control |
| Oracle Cloud Always Free | free | 30 min | 24/7 for $0, ARM VM, needs a card for verification |
| Fly.io | pay as you go, cents to a few € | 10 min | `fly deploy`, no server to patch |
| Render / Replit free tiers | free | — | **do not use**: free web services sleep when idle |

> Prices and free tiers change often — check the provider's current pricing page
> before committing. Any host that can run a Docker container or `python -m
> ryause_bot` will work.

---

## Option A — your own PC (start here)

You already have this working. To make it survive reboots:

```powershell
$dir = "C:\Users\dinhv\IdeaProjects\OpenB4\Ryause Discord Bot"

$action  = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$dir\run.ps1`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable

Register-ScheduledTask -TaskName "Ryause Discord Bot" -Action $action -Trigger $trigger `
    -Settings $settings -Description "Ryause community bot"
```

Keep the machine awake while it is plugged in (optional):

```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
```

Undo it later with the same command and a non-zero value, e.g. `30`.

**Limitation:** the bot goes offline when the PC sleeps or shuts down, and slash
commands answer with *"The application did not respond"* while it is down.

---

## Option B — Railway (easiest always-on)

Railway builds the `Dockerfile` and keeps the process running.

1. <https://railway.app> → **New Project → Deploy from GitHub repo** →
   `Ryause-Discord-Bot`. Railway detects the Dockerfile automatically.
2. Open the service → **Variables → Raw editor** and paste:

   ```env
   DISCORD_TOKEN=...
   DISCORD_GUILD_ID=...
   SUPABASE_URL=https://lqkokegmgwtfilscrjay.supabase.co
   SUPABASE_SERVICE_KEY=...
   GITHUB_TOKEN=...
   STAFF_ROLE_IDS=...
   LOG_CHANNEL_ID=...
   ```

3. **Deploy**. The log should end with `Logged in as <bot> ...`.
4. Leave the start command empty — the Dockerfile `CMD` is correct.
5. Do **not** add a public domain or port; nothing needs to reach the bot.

Updates: push to `main` and Railway redeploys.

> Stop the copy on your PC first. Two processes on one token fight over the
> gateway and commands get answered twice.

---

## Option C — a small VPS (recommended for a public server)

Any Ubuntu 22.04/24.04 box works. As root:

```bash
# 1. Docker
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker

# 2. Code
mkdir -p /opt && cd /opt
git clone https://github.com/SkidderiumX/Ryause-Discord-Bot.git ryause-bot
cd ryause-bot

# 3. Secrets
cp .env.example .env
nano .env        # fill in the values, save with Ctrl+O, exit with Ctrl+X
chmod 600 .env

# 4. Run
docker compose up -d --build
docker compose logs -f
```

That is the whole deployment. `docker-compose.yml` uses
`restart: unless-stopped`, so the container comes back after a reboot or a crash.

Updating later:

```bash
cd /opt/ryause-bot
git pull
docker compose up -d --build
```

Useful commands:

```bash
docker compose logs -f --tail 100   # follow the log
docker compose restart              # restart
docker compose down                 # stop
docker compose ps                   # is it up?
docker stats ryause-bot             # RAM / CPU (expect ~80-120 MB)
```

A 1 vCPU / 1 GB RAM instance is plenty. Because the bot never accepts inbound
traffic, firewall rules can stay at SSH only.

---

## Option D — Oracle Cloud Always Free (24/7 at $0)

1. Sign up at <https://cloud.oracle.com/free> (a card is required for identity
   verification; the Always Free resources are not charged).
2. **Create Instance** → image **Canonical Ubuntu 24.04** → shape
   **VM.Standard.A1.Flex** (Ampere ARM, up to 4 OCPU / 24 GB free) → download
   the SSH key → create.
3. Open the SSH port in the subnet's security list (default rule covers 22).
4. Follow **Option C** from step 1.

ARM is fine: `discord.py` and `requests` have `aarch64` wheels.

Keep an eye on the *idle* reclaim policy: Oracle may stop instances that sit at
near-zero CPU for long periods. A bot that handles Discord traffic is normally
fine, but this is worth knowing.

---

## Option E — Fly.io

```bash
fly auth signup            # or: fly auth login
cd "Ryause Discord Bot"
fly launch --no-deploy     # keep the existing fly.toml, pick a unique app name
fly secrets set DISCORD_TOKEN=... SUPABASE_URL=... SUPABASE_SERVICE_KEY=...
fly secrets set GITHUB_TOKEN=... DISCORD_GUILD_ID=... STAFF_ROLE_IDS=...
fly deploy
fly logs
```

`fly.toml` already sets a 256 MB VM in Singapore and no public service. Scale the
machine count to **1** — two machines means two gateway connections.

---

## Things that apply to every host

**Secrets.** Only `DISCORD_TOKEN`, `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` are
required. `GITHUB_TOKEN` enables approval PRs; without it approvals still work but
no pull request is opened. Never put these in `index.json`, the website or the
client.

**One instance only.** A second copy with the same token causes duplicate
replies and random gateway disconnects.

**Restart policy.** Whatever the host, the bot must come back after a crash:
`restart: unless-stopped` (Compose), `Restart=always` (systemd/Railway/Fly).

**Health.** There is no HTTP endpoint to probe. Watch the log line
`Logged in as ...` and use the optional `LOG_CHANNEL_ID` so uploads and approvals
show up in Discord.

**Disk.** Nothing important is written locally: `data/cache/` only holds a copy
of the last `index.json` per catalogue, and it is disposable.

**First login.** Set `DISCORD_GUILD_ID` so `/usercontent` and `/profiles` appear
immediately. Global sync can take up to an hour, and it looks like the bot is
broken while you wait.

**Verify before deploying:**

```bash
python -m ryause_bot --check
```

It prints the resolved configuration and warns about a missing GitHub token, a
publishable key pasted instead of the service key, or an empty staff list.
