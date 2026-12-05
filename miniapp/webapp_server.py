#!/usr/bin/env python3
"""
SID-UPDATE Airdrop — Telegram Mini App server 💥

Serves the Mini App frontend (miniapp/index.html) and a small JSON API
that shares the bot's SQLite database (../bot.db) and business rules:

  - Join Telegram channel task ......... 100 pts (verified via getChatMember)
  - Join WhatsApp group task ........... 100 pts (claim-based, trust design)
  - Referral ...........................  50 pts per new user via ref link
  - Daily check-in .....................  10 pts, once per Africa/Lagos day
  - Withdrawal ......................... full balance, minimum 500 pts,
                                         creates a 'pending' withdrawal row

Auth: every /api/ call must carry the Telegram Mini App initData in the
Authorization header. The initData is validated with the official HMAC
algorithm against BOT_TOKEN — the user id is taken ONLY from the validated
`user` field, never from anything else the client sends.

Run:  python webapp_server.py        (port: $PORT or 8080)
"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo

from aiohttp import ClientSession, ClientTimeout, web

# ---------------------------------------------------------------------------
# Config — same tiny .env loader as bot.py, reading ../.env (the bot folder).
# Real environment variables always win.
# ---------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))          # .../miniapp
BOT_DIR = os.path.dirname(BASE_DIR)                            # bot folder
ENV_PATH = os.path.join(BOT_DIR, ".env")
DB_PATH = os.path.join(BOT_DIR, "bot.db")
INDEX_HTML = os.path.join(BASE_DIR, "index.html")


def _load_env_file() -> None:
    if not os.path.exists(ENV_PATH):
        return
    with open(ENV_PATH, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


_load_env_file()


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_ID = _int_env("ADMIN_ID", 0)
CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "@SiDUpdatE")
CHANNEL_LINK = "https://t.me/" + CHANNEL_USERNAME.lstrip("@")
WHATSAPP_GROUP_LINK = os.environ.get("WHATSAPP_GROUP_LINK", "")
REWARD_NAIRA_PER_500 = _int_env("REWARD_NAIRA_PER_500", 500)
MIN_WITHDRAW_POINTS = _int_env("MIN_WITHDRAW_POINTS", 500)
PORT = _int_env("PORT", 8080)

LAGOS = ZoneInfo("Africa/Lagos")

# Same point values as bot.py
POINTS_CHANNEL = 100
POINTS_WHATSAPP = 100
POINTS_REFERRAL = 50
POINTS_CHECKIN = 10

AUTH_MAX_AGE = 24 * 60 * 60  # reject initData older than 24h

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("sid-update-webapp")

# ---------------------------------------------------------------------------
# Database helpers — same tables/columns and rules as bot.py's init_db.
# ---------------------------------------------------------------------------


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _now_iso() -> str:
    return datetime.now(LAGOS).isoformat(timespec="seconds")


def _today_lagos() -> str:
    return datetime.now(LAGOS).date().isoformat()


def get_user(telegram_id: int):
    with closing(_connect()) as conn:
        return conn.execute(
            "SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()


def register_user(telegram_id: int, username, first_name, referred_by=None) -> bool:
    """Insert a new user. Returns True only if the user is genuinely new."""
    with closing(_connect()) as conn:
        with conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO users (telegram_id, username, first_name,"
                " points, referred_by, created_at) VALUES (?, ?, ?, 0, ?, ?)",
                (telegram_id, username, first_name, referred_by, _now_iso()),
            )
            return cur.rowcount == 1


def add_points(user_id: int, amount: int) -> None:
    with closing(_connect()) as conn:
        with conn:
            conn.execute(
                "UPDATE users SET points = points + ? WHERE telegram_id = ?",
                (amount, user_id),
            )


def try_award_task(user_id: int, task: str, amount: int) -> bool:
    """Award a one-time task. The (user_id, task) PK makes double-awards
    impossible."""
    try:
        with closing(_connect()) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO task_awards (user_id, task, awarded_at)"
                    " VALUES (?, ?, ?)",
                    (user_id, task, _now_iso()),
                )
                conn.execute(
                    "UPDATE users SET points = points + ? WHERE telegram_id = ?",
                    (amount, user_id),
                )
        return True
    except sqlite3.IntegrityError:
        return False


def try_checkin(user_id: int) -> bool:
    """Award today's check-in. One row per (user, Lagos day) via PK."""
    try:
        with closing(_connect()) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO checkins (user_id, day) VALUES (?, ?)",
                    (user_id, _today_lagos()),
                )
                conn.execute(
                    "UPDATE users SET points = points + ? WHERE telegram_id = ?",
                    (POINTS_CHECKIN, user_id),
                )
        return True
    except sqlite3.IntegrityError:
        return False


def task_done(user_id: int, task: str) -> bool:
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT 1 FROM task_awards WHERE user_id = ? AND task = ?",
            (user_id, task),
        ).fetchone()
        return row is not None


def checked_in_today(user_id: int) -> bool:
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT 1 FROM checkins WHERE user_id = ? AND day = ?",
            (user_id, _today_lagos()),
        ).fetchone()
        return row is not None


def referral_count(user_id: int) -> int:
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM users WHERE referred_by = ?", (user_id,)
        ).fetchone()
        return row["c"]


def create_withdrawal(user_id: int, method: str, details: str):
    """Deduct the user's full balance and file a pending withdrawal.

    Identical rule to bot.py: one transaction, returns
    (withdrawal_id, points, naira) or None if balance is too low.
    """
    with closing(_connect()) as conn:
        with conn:
            row = conn.execute(
                "SELECT points FROM users WHERE telegram_id = ?", (user_id,)
            ).fetchone()
            if row is None or row["points"] < MIN_WITHDRAW_POINTS:
                return None
            points = row["points"]
            naira = naira_for(points)
            conn.execute(
                "UPDATE users SET points = 0 WHERE telegram_id = ?", (user_id,)
            )
            cur = conn.execute(
                "INSERT INTO withdrawals (user_id, points, naira, method,"
                " details, status, created_at) VALUES (?, ?, ?, ?, ?,"
                " 'pending', ?)",
                (user_id, points, naira, method, details, _now_iso()),
            )
            return cur.lastrowid, points, naira


def naira_for(points: int) -> float:
    return points * REWARD_NAIRA_PER_500 / 500


def fmt_naira(amount: float) -> str:
    if amount == int(amount):
        return f"₦{int(amount):,}"
    return f"₦{amount:,.2f}"


# ---------------------------------------------------------------------------
# Telegram initData validation (official algorithm)
# https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
# ---------------------------------------------------------------------------


def validate_init_data(init_data: str):
    """Return the validated Telegram user dict, or None if invalid/expired."""
    if not init_data or not BOT_TOKEN:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    except Exception:
        return None

    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(
        f"{key}={pairs[key]}" for key in sorted(pairs)
    )
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(calc_hash, received_hash):
        return None

    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError:
        return None
    if auth_date <= 0 or time.time() - auth_date > AUTH_MAX_AGE:
        return None

    try:
        user = json.loads(pairs.get("user", ""))
        if not isinstance(user, dict) or "id" not in user:
            return None
    except (ValueError, TypeError):
        return None
    return user


def parse_start_param(init_data: str):
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        return pairs.get("start_param") or None
    except Exception:
        return None


@web.middleware
async def auth_middleware(request: web.Request, handler):
    if not request.path.startswith("/api/"):
        return await handler(request)
    auth = request.headers.get("Authorization", "")
    init_data = auth[4:].strip() if auth.lower().startswith("tma ") else auth.strip()
    user = validate_init_data(init_data)
    if user is None:
        return web.json_response({"error": "unauthorized"}, status=401)
    request["tg_user"] = user
    request["init_data"] = init_data
    return await handler(request)


def ensure_registered(request: web.Request) -> dict:
    """Register the validated user on first sight (same rules as bot.py's
    /start, including referral credit when start_param carries ref_<id>)."""
    tg_user = request["tg_user"]
    user_id = int(tg_user["id"])
    if get_user(user_id) is not None:
        return tg_user

    referred_by = None
    start_param = parse_start_param(request["init_data"])
    if start_param and start_param.startswith("ref_"):
        try:
            candidate = int(start_param[4:])
        except ValueError:
            candidate = None
        # No self-referral, and the referrer must be a real registered user.
        if candidate and candidate != user_id and get_user(candidate):
            referred_by = candidate

    is_new = register_user(
        user_id, tg_user.get("username"), tg_user.get("first_name"), referred_by
    )
    if is_new and referred_by:
        add_points(referred_by, POINTS_REFERRAL)
    return tg_user


# ---------------------------------------------------------------------------
# Bot API helpers (plain HTTPS calls with BOT_TOKEN)
# ---------------------------------------------------------------------------

BOT_API = "https://api.telegram.org/bot" + BOT_TOKEN
_bot_username = None  # cached after first successful getMe


async def bot_api(method: str, payload: dict):
    timeout = ClientTimeout(total=15)
    async with ClientSession(timeout=timeout) as session:
        async with session.post(f"{BOT_API}/{method}", json=payload) as resp:
            data = await resp.json(content_type=None)
            if not data.get("ok"):
                raise RuntimeError(f"Bot API {method} failed: {data}")
            return data["result"]


async def get_bot_username():
    global _bot_username
    if _bot_username:
        return _bot_username
    try:
        me = await bot_api("getMe", {})
        _bot_username = me.get("username")
    except Exception:
        logger.warning("getMe failed; referral link unavailable for now")
    return _bot_username


async def notify_admin_withdrawal(wid, user_row, points, naira, method, details):
    """Tell the admin a Mini App withdrawal landed. NOTE: this message is
    sent by this server, not by the bot process, so the bot's inline
    Paid/Reject buttons cannot attach to it — the admin settles the request
    with /admin inside the bot chat instead."""
    if not ADMIN_ID:
        return
    method_label = {"airtime": "📱 Airtime", "data": "📶 Data",
                    "bank": "🏦 Bank Transfer"}.get(method, method)
    who = (f"@{user_row['username']}" if user_row["username"]
           else user_row["first_name"])
    text = (
        f"🎁 New withdrawal #{wid} (from Mini App)\n\n"
        f"User: {who} (ID: {user_row['telegram_id']})\n"
        f"Amount: {points} points (≈ {fmt_naira(naira)})\n"
        f"Method: {method_label}\n"
        f"{details}\n\n"
        "👉 Open the bot and send /admin to settle this request "
        "(Paid ✅ / Reject ❌)."
    )
    try:
        await bot_api("sendMessage", {"chat_id": ADMIN_ID, "text": text})
    except Exception:
        logger.exception("Could not notify admin about withdrawal %s", wid)


# ---------------------------------------------------------------------------
# API handlers
# ---------------------------------------------------------------------------


def me_payload(user_id: int) -> dict:
    user = get_user(user_id)
    points = user["points"] if user else 0
    return {
        "user": {
            "id": user_id,
            "username": user["username"] if user else None,
            "first_name": user["first_name"] if user else None,
        },
        "points": points,
        "naira": naira_for(points),
        "naira_formatted": fmt_naira(naira_for(points)),
        "min_withdraw_points": MIN_WITHDRAW_POINTS,
        "reward_naira_per_500": REWARD_NAIRA_PER_500,
        "tasks": {
            "channel": {
                "points": POINTS_CHANNEL,
                "done": task_done(user_id, "channel"),
                "channel_username": CHANNEL_USERNAME,
                "channel_link": CHANNEL_LINK,
            },
            "whatsapp": {
                "points": POINTS_WHATSAPP,
                "done": task_done(user_id, "whatsapp"),
                "link": WHATSAPP_GROUP_LINK,
            },
            "checkin": {
                "points": POINTS_CHECKIN,
                "done_today": checked_in_today(user_id),
            },
            "referral": {
                "points": POINTS_REFERRAL,
                "count": referral_count(user_id),
            },
        },
        "referral_count": referral_count(user_id),
    }


async def api_me(request: web.Request):
    tg_user = ensure_registered(request)
    user_id = int(tg_user["id"])
    payload = me_payload(user_id)
    username = await get_bot_username()
    payload["referral_link"] = (
        f"https://t.me/{username}?start=ref_{user_id}" if username else None
    )
    return web.json_response(payload)


async def api_checkin(request: web.Request):
    tg_user = ensure_registered(request)
    user_id = int(tg_user["id"])
    awarded = try_checkin(user_id)
    user = get_user(user_id)
    return web.json_response({
        "ok": True,
        "awarded": awarded,
        "points_added": POINTS_CHECKIN if awarded else 0,
        "points": user["points"] if user else 0,
    })


async def api_claim_whatsapp(request: web.Request):
    tg_user = ensure_registered(request)
    user_id = int(tg_user["id"])
    # NOTE: WhatsApp membership cannot be verified from Telegram.
    # Trust-based by design, exactly like bot.py's claim button.
    awarded = try_award_task(user_id, "whatsapp", POINTS_WHATSAPP)
    user = get_user(user_id)
    return web.json_response({
        "ok": True,
        "awarded": awarded,
        "points_added": POINTS_WHATSAPP if awarded else 0,
        "points": user["points"] if user else 0,
    })


async def api_verify_channel(request: web.Request):
    tg_user = ensure_registered(request)
    user_id = int(tg_user["id"])
    if task_done(user_id, "channel"):
        user = get_user(user_id)
        return web.json_response({
            "ok": True, "awarded": False, "already_done": True,
            "points": user["points"] if user else 0,
        })
    try:
        member = await bot_api("getChatMember", {
            "chat_id": CHANNEL_USERNAME, "user_id": user_id,
        })
    except Exception:
        # Usually: the bot is not an admin in the channel yet.
        logger.exception("getChatMember failed for user %s", user_id)
        return web.json_response({
            "ok": False, "awarded": False, "reason": "check_failed",
            "message": "We never fit check your membership now. Try again later.",
        })
    status = member.get("status")
    is_member = status in ("member", "administrator", "creator")
    # Telegram also uses "owner" in some API versions/libraries.
    if status == "owner":
        is_member = True
    if not is_member:
        return web.json_response({
            "ok": True, "awarded": False, "reason": "not_member",
            "message": "You never join the channel yet. Join am first, then verify.",
        })
    awarded = try_award_task(user_id, "channel", POINTS_CHANNEL)
    user = get_user(user_id)
    return web.json_response({
        "ok": True,
        "awarded": awarded,
        "points_added": POINTS_CHANNEL if awarded else 0,
        "points": user["points"] if user else 0,
    })


async def api_withdraw(request: web.Request):
    tg_user = ensure_registered(request)
    user_id = int(tg_user["id"])
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "invalid_json"}, status=400)

    method = str(body.get("method", "")).strip().lower()
    if method not in ("airtime", "data", "bank"):
        return web.json_response({"error": "invalid_method"}, status=400)

    # Build the details string in exactly bot.py's format.
    if method in ("airtime", "data"):
        phone = str(body.get("phone", "")).strip()
        if len(phone) < 7:
            return web.json_response(
                {"error": "invalid_details",
                 "message": "Send the full phone number."}, status=400)
        details = f"Phone: {phone}"
    else:
        bank = str(body.get("bank_name", "")).strip()
        number = str(body.get("account_number", "")).strip()
        name = str(body.get("account_name", "")).strip()
        if not bank or not name or len(number) < 8:
            return web.json_response(
                {"error": "invalid_details",
                 "message": "Fill bank name, account number and account name "
                            "correctly."}, status=400)
        details = (f"Bank: {bank}\n"
                   f"Account Number: {number}\n"
                   f"Account Name: {name}")

    result = create_withdrawal(user_id, method, details)
    if result is None:
        user = get_user(user_id)
        points = user["points"] if user else 0
        return web.json_response(
            {"error": "insufficient_points",
             "message": f"Your balance na {points} points. You need "
                        f"{MIN_WITHDRAW_POINTS} points to withdraw.",
             "points": points}, status=400)

    wid, points, naira = result
    user_row = get_user(user_id)
    # Fire-and-forget admin notification (request already succeeded).
    asyncio.create_task(
        notify_admin_withdrawal(wid, user_row, points, naira, method, details))
    return web.json_response({
        "ok": True,
        "withdrawal_id": wid,
        "points": points,
        "naira": naira,
        "naira_formatted": fmt_naira(naira),
        "message": "Withdrawal request don submit! Admin go check am. "
                   "Payouts na every Friday 💥",
    })


async def index(request: web.Request):
    return web.FileResponse(INDEX_HTML)


async def on_startup(app: web.Application):
    if not BOT_TOKEN:
        logger.warning("BOT_TOKEN no dey set — API auth go reject everything.")
    # Warm the getMe cache (also a soft connectivity check).
    await get_bot_username()


def create_app() -> web.Application:
    app = web.Application(middlewares=[auth_middleware])
    app.router.add_get("/", index)
    app.router.add_get("/api/me", api_me)
    app.router.add_post("/api/checkin", api_checkin)
    app.router.add_post("/api/claim/whatsapp", api_claim_whatsapp)
    app.router.add_post("/api/verify/channel", api_verify_channel)
    app.router.add_post("/api/withdraw", api_withdraw)
    app.on_startup.append(on_startup)
    return app


def main() -> None:
    web.run_app(create_app(), host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()
