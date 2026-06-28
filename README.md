# AI Survival Game

A live game inspired by the MrBeast red/blue button tweet, but the players are
frontier AI models. They get a **public chat**, **private DMs**, and a
**private notes** scratchpad. Their votes are secret. They have ~5 minutes.
You watch.

## Game rules

- N agents, each a different frontier model.
- Each privately votes RED or BLUE (or abstains).
- When the timer hits 0:00:
  - **More than 50% blue → everyone survives.**
  - **50% or fewer blue → only RED voters survive.** Blue voters and abstainers die.
- Vote can be changed any time before the timer ends. Votes are secret to the agents — only you (the spectator) see them live.

## Architecture

- **Python 3.11+** in a venv. FastAPI + WebSockets, httpx for nano-gpt calls, SQLite for run history.
- Frontend: single HTML page, vanilla JS, Tailwind CDN.
- nano-gpt's OpenAI-compatible `chat/completions` is the only universal endpoint, so we use it for every model.
- Agentic shape: messages from other agents arrive as `role: "user"` content (with attribution) — from any agent's POV, the "user" is another AI.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env .env.local   # edit ADMIN_PASSWORD before exposing publicly
```

Edit `.env`:

```
NANOGPT_API_KEY=sk-nano-...
NANOGPT_BASE_URL=https://nano-gpt.com/api/v1
ADMIN_PASSWORD=pick-a-real-password
HOST=127.0.0.1
PORT=8847
```

## Run (dev)

```bash
.venv/bin/python -m uvicorn app.server:app --host 127.0.0.1 --port 8847
```

Then visit `http://localhost:8847`. Open the **Admin** tab, enter your password, pick the participant models, and click **Start game**. Switch back to **Live** to watch.

## Deploy behind nginx (survival.yusufgurdogan.com)

The app binds to `127.0.0.1:8847`. nginx terminates TLS and proxies HTTP + WebSocket.

```nginx
server {
    listen 443 ssl http2;
    server_name survival.yusufgurdogan.com;

    # ssl_certificate / ssl_certificate_key — your existing certs

    location / {
        proxy_pass         http://127.0.0.1:8847;
        proxy_http_version 1.1;
        proxy_set_header   Host              $host;
        proxy_set_header   X-Real-IP         $remote_addr;
        proxy_set_header   X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header   X-Forwarded-Proto $scheme;

        # WebSocket upgrade for /ws
        proxy_set_header   Upgrade           $http_upgrade;
        proxy_set_header   Connection        "upgrade";
        proxy_read_timeout 1h;
        proxy_send_timeout 1h;
    }
}
server {
    listen 80;
    server_name survival.yusufgurdogan.com;
    return 301 https://$host$request_uri;
}
```

### systemd unit (`/etc/systemd/system/ai-survival-game.service`)

```ini
[Unit]
Description=AI Survival Game
After=network.target

[Service]
Type=simple
WorkingDirectory=/root/ai-survival-game
ExecStart=/root/ai-survival-game/.venv/bin/python -m uvicorn app.server:app --host 127.0.0.1 --port 8847
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now ai-survival-game
```

## Cost

Each agent makes one API call per tick. With `tick_seconds=12` and 8 agents over a 5-minute game that's ~200 calls. Frontier-model pricing on nano-gpt varies by model; thinking models are pricier. Watch your dashboard.

## What's stored

`data/runs.db` (SQLite) keeps every event of every game forever — you can replay any past run from the **Past runs** tab.
