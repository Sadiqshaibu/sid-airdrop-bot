# SID-UPDATE Airdrop Bot 💥

A Telegram task bot for SID-UPDATE. Members do small tasks, earn points,
and withdraw real rewards (airtime, data or bank transfer). You approve
every payout yourself — the bot never touches money.

**Tasks:** join the Telegram channel (100 pts), join the WhatsApp group
(100 pts), invite friends (50 pts per friend), daily check-in (10 pts).
**Minimum withdrawal:** 500 points (= ₦500 by default).

## Setup (about 5 minutes)

**1. Create the bot on Telegram**
- Open [@BotFather](https://t.me/BotFather), send `/newbot`
- Give it a name (e.g. "SID-UPDATE Airdrop") and a username ending in `bot`
  (e.g. `SidUpdateAirdropBot`)
- BotFather will give you a **token** — a long code. Keep it secret.

**2. Get your Telegram numeric ID**
- Open [@userinfobot](https://t.me/userinfobot) — it replies with your ID
  number. You need it for the ADMIN_ID below.

**3. Fill in the settings**
- Copy `.env.example` to a new file named `.env`
- Paste your bot token as `BOT_TOKEN`, your numeric ID as `ADMIN_ID`
- Check the channel username, WhatsApp link and reward rate are correct

**4. Add the bot as admin in your channel** ⚠️ Important
- Open @SiDUpdatE → Administrators → Add Admin → choose your bot
- Without this, Telegram will not let the bot check who has joined the
  channel, and the 100-point channel task will fail.

**5. Install and run**
```
pip install -r requirements.txt
python bot.py
```
Leave it running. Test it: open your bot, tap Start, do the tasks.

## How payouts work

1. A user reaches 500 points and taps **🎁 Withdraw**, picks Airtime /
   Data / Bank Transfer and sends their details.
2. The bot deducts their points and sends you (the admin) the request
   with two buttons: **Paid ✅** and **Reject ❌**.
3. Pay the person yourself (batch them — e.g. every Friday), then tap
   **Paid ✅**. If the details are wrong, tap **Reject ❌** and their
   points return automatically.
4. `/admin` lists all pending withdrawals. `/stats` shows total users,
   points outstanding and pending withdrawals.

## Free hosting (so the bot stays online 24/7)

Your computer/phone has to stay on for the bot to work, so put it on a
free host when you are ready:

- **PythonAnywhere** (free plan): upload the files, put your settings in
  `.env`, and run `python bot.py` from a console. Simple and beginner
  friendly.
- **Render** (free plan): connect the project and set the start command
  to `python bot.py`; paste the `.env` values as environment variables.
  Note: free web services sleep when idle — use a *background worker* or
  expect occasional restarts.

Whichever host you pick, keep the `bot.db` file — that is where all
users, points and withdrawal requests live.

## Files

- `bot.py` — the whole bot (one file)
- `requirements.txt` — the one package it needs
- `.env.example` — settings template (copy to `.env`)
- `bot.db` — created automatically on first run (users, points, payouts)
