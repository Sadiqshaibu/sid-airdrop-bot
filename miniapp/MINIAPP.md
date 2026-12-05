# SID Airdrop — Telegram Mini App 💥

The Mini App is the web version of the SID-UPDATE airdrop bot: users see
their balance, do the same tasks, invite friends and withdraw — all inside
Telegram, in one fine page. It shares the bot's database (`../bot.db`) and
points rules, so points earned in the bot and in the Mini App are the same
money.

## Files

- `index.html` — the Mini App page (single file, no frameworks)
- `webapp_server.py` — aiohttp server: serves the page at `/` and the API
  under `/api/`, validates Telegram `initData` on every API call
- `requirements-webapp.txt` — extra dependency for the server (aiohttp).
  The bot's own `requirements.txt` is unchanged.

## How to run

```bash
cd sid-update-airdrop-bot/miniapp
pip install -r requirements-webapp.txt
python webapp_server.py
```

- Port: the `PORT` environment variable, or **8080** by default.
- Config comes from the same `../.env` the bot uses (BOT_TOKEN, ADMIN_ID,
  CHANNEL_USERNAME, WHATSAPP_GROUP_LINK, REWARD_NAIRA_PER_500,
  MIN_WITHDRAW_POINTS). No separate settings.
- Run it on the **same host as the bot** — both processes must see the
  same `bot.db` file.

## Telegram needs a public HTTPS address

Telegram will only open a Mini App from a **public HTTPS URL** — a
`localhost` or plain-HTTP address will not work. So before users can open
it, deploy the server somewhere with a public HTTPS address (for example
the same Render / PythonAnywhere host as the bot, or any VPS with a
domain + HTTPS certificate, or a tunnel for testing).

## Point the bot at the Mini App

Once the server is live at, say, `https://your-host.example/`, connect it
to @SidAirdropBot one of two ways:

**Option A — BotFather (no code):**

1. Open **@BotFather** → `/mybots` → **SID Airdrop**
2. **Bot Settings → Menu Button** (or send `/setmenubutton`)
3. Send the Mini App's HTTPS URL when asked, and a label like
   `🎁 Airdrop App`

**Option B — Bot API (one call):**

```bash
curl -X POST "https://api.telegram.org/bot<BOT_TOKEN>/setChatMenuButton" \
  -H "Content-Type: application/json" \
  -d '{"menu_button": {"type": "web_app", "text": "🎁 Airdrop App",
       "web_app": {"url": "https://your-host.example/"}}}'
```

After that, a menu button beside the message box in the bot chat opens
the Mini App.

## Two things to remember

- **Channel task check:** the bot must be an **admin in @SiDUpdatE**,
  otherwise Telegram will not let it verify who joined the channel (same
  requirement as the bot's own Verify button).
- **Withdrawals from the Mini App:** the server notifies the admin by
  Telegram message, but the one-tap Paid ✅ / Reject ❌ buttons only work
  on messages the bot itself sends. For Mini App withdrawals, the
  notification tells the admin to open the bot and send **/admin** to
  settle the request. The request itself (points deducted, pending row)
  is created exactly like a bot withdrawal.
