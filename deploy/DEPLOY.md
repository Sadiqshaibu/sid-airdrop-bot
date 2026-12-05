# How to Put SID Airdrop Online (Render) 🚀

Na step by step be this — the bot (@SidAirdropBot) and the Mini App go
live together as ONE free service for Render. Take am small small, no
rush. Everything here na with your phone you fit do am.

Wetin you go get for the end: one address like
`https://sid-airdrop-bot.onrender.com` — na that address be the Mini
App house, and the bot go dey run for the same place, 24/7.

---

## Step 1 — GitHub account + repo

1. Go to **github.com** → sign up (free) if you never get account.
2. Tap **+** (top right) → **New repository**.
3. Name am: **sid-airdrop-bot**
4. Make am **Public**. Tap **Create repository**. Leave am empty for now.

## Step 2 — Upload the project files

Upload these files and folders from the `sid-update-airdrop-bot`
project folder into the repo — nothing more, nothing less:

- `bot.py`
- `requirements.txt`
- `.env.example`
- `README.md`
- the whole **`miniapp/`** folder (index.html, webapp_server.py,
  requirements-webapp.txt, MINIAPP.md)
- the whole **`deploy/`** folder (run_all.py, requirements-deploy.txt,
  render.yaml, DEPLOY.md, .gitignore)
- **One extra step:** copy `deploy/render.yaml` to the **root** of the
  repo too (same level as bot.py) — Render dey find am there if you
  use Blueprint. And copy `deploy/.gitignore` to the root as
  **`.gitignore`** (the file in deploy/ don ready, na just to copy am).

### ⚠️ No upload these ones — ever:

- **`.env`** — na where your bot token dey. Secret! If e enter GitHub,
  anybody fit steal your bot.
- **`bot.db`** — your local user/points database. The online one go
  start fresh.
- **`.venv/`** — local Python installation folder. Big and useless
  online.

The `.gitignore` file na your guard: once e dey the root, GitHub go
automatically skip .env, bot.db, .venv, __pycache__ and bot.log even
if you mistakenly select them.

## Step 3 — Render account + service

1. Go to **render.com** → sign up (you fit use your GitHub account
   login — easier).
2. Tap **New** → **Web Service**.
3. Connect your GitHub and pick the **sid-airdrop-bot** repo.
   (Alternative: **New → Blueprint** and Render go read the
   `render.yaml` for root — settings go fill themselves.)
4. Settings (if you dey do am manually):
   - **Name:** sid-airdrop-bot
   - **Runtime:** Python
   - **Build Command:** `pip install -r deploy/requirements-deploy.txt`
   - **Start Command:** `python deploy/run_all.py`
   - **Plan:** Free

## Step 4 — Set the secret settings (Environment Variables)

For the Render dashboard for your service: **Environment → Add
Environment Variable**. Add these SIX keys. The values na the same
ones wey dey your local `.env` file — copy them from there (ask Rafael
to show you the .env if you no see am). **No type the values for
GitHub o, na only for Render dashboard.**

- `BOT_TOKEN`
- `ADMIN_ID`
- `CHANNEL_USERNAME`
- `WHATSAPP_GROUP_LINK`
- `REWARD_NAIRA_PER_500`
- `MIN_WITHDRAW_POINTS`

## Step 5 — Deploy and collect your address

1. Tap **Create Web Service** / **Deploy**. Wait small — first build
   fit take some minutes.
2. When e show **Live** 🟢, copy your address from the top of the
   dashboard — e go be like `https://sid-airdrop-bot.onrender.com`.
3. Send the address to Rafael.

## Step 6 — Point Telegram at the new address

1. **Mini App button:** Open **@BotFather** → send `/setmenubutton`
   → pick **SID Airdrop** → paste your onrender.com address → label
   am `🎁 Airdrop App`.
2. **Channel check:** Add **@SidAirdropBot** as **admin** for your
   **@SiDUpdatE** channel (if you never do am) — without that one,
   the "Join channel" task no fit verify anybody.

## Step 7 — Know the free-tier behaviour

- Render free service dey **sleep** after about 15 minutes wey nobody
  touch am. The first person wey open am after sleep go wait like
  30–60 seconds make e wake. Na normal free-tier behaviour be that,
  no be fault.
- **Rafael go run a small keep-alive ping from his side** — e go dey
  knock the address every few minutes so the service go dey awake
  for busy hours.
- The bot's database for Render na fresh one (local bot.db no follow
  come) — everybody go register fresh for the online bot. Points wey
  dey the local test bot no go transfer.

---

## After deploy — checklist ✅

Do these ones one by one:

1. Open **@SidAirdropBot** → send **/start** → the bot must answer.
2. Tap the **🎁 Airdrop App** menu button beside the message box →
   the Mini App must open and show your balance.
3. Do one small task (daily check-in) for the Mini App and for the
   bot — confirm say na the SAME balance dey show for both.
4. Send **/admin** and **/stats** as yourself — confirm the admin
   side dey work.
5. **Regenerate the bot token (important):** the first token pass
   through WhatsApp chat before, so e no be fully secret again.
   Open **@BotFather** → `/mybots` → **SID Airdrop** → **API Token**
   → **Revoke current token** — e go give you new one. Then update
   the new token for BOTH places:
   - Render dashboard → Environment → `BOT_TOKEN` (the service go
     restart by itself), and
   - the local `.env` file (tell Rafael, e go update am).
   After this one, the old token wey pass chat don die completely. 🔒
6. Announce for @SiDUpdatE say the airdrop don start — only when
   steps 1–5 don pass. 🎉
