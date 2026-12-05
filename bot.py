#!/usr/bin/env python3
"""
SID-UPDATE Airdrop Bot 💥

A task/airdrop bot for the SID-UPDATE brand (SantaSwap style):
users do small tasks, earn points, and request withdrawals.
The admin (Sadiq) reviews each request and pays manually.

Storage: SQLite (stdlib sqlite3), file bot.db next to this script.
Run:     python bot.py   (long-polling, no webhook)
"""

import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

# ---------------------------------------------------------------------------
# Tiny .env loader (stdlib only, so requirements.txt stays at one package).
# Reads KEY=VALUE lines from a .env file beside this script; real environment
# variables always win.
# ---------------------------------------------------------------------------

def _load_env_file() -> None:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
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
ADMIN_ID = _int_env("ADMIN_ID", 0)  # Sadiq's numeric Telegram ID
CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "@SiDUpdatE")
CHANNEL_LINK = "https://t.me/" + CHANNEL_USERNAME.lstrip("@")
WHATSAPP_GROUP_LINK = os.environ.get("WHATSAPP_GROUP_LINK", "")
REWARD_NAIRA_PER_500 = _int_env("REWARD_NAIRA_PER_500", 500)
MIN_WITHDRAW_POINTS = _int_env("MIN_WITHDRAW_POINTS", 500)

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bot.db")
LAGOS = ZoneInfo("Africa/Lagos")

POINTS_CHANNEL = 100
POINTS_WHATSAPP = 100
POINTS_REFERRAL = 50
POINTS_CHECKIN = 10

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("sid-update-bot")

# Conversation states for the withdraw flow
WD_PHONE, WD_BANK_NAME, WD_BANK_NUMBER, WD_BANK_ACCT_NAME = range(4)

# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with closing(_connect()) as conn:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    telegram_id INTEGER PRIMARY KEY,
                    username    TEXT,
                    first_name  TEXT,
                    points      INTEGER NOT NULL DEFAULT 0,
                    referred_by INTEGER,
                    created_at  TEXT NOT NULL
                );
                -- One award per one-time task per user: enforced by the PK.
                CREATE TABLE IF NOT EXISTS task_awards (
                    user_id    INTEGER NOT NULL,
                    task       TEXT NOT NULL,
                    awarded_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, task)
                );
                -- Daily check-in: one row per user per Lagos calendar day.
                CREATE TABLE IF NOT EXISTS checkins (
                    user_id INTEGER NOT NULL,
                    day     TEXT NOT NULL,
                    PRIMARY KEY (user_id, day)
                );
                CREATE TABLE IF NOT EXISTS withdrawals (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id    INTEGER NOT NULL,
                    points     INTEGER NOT NULL,
                    naira      REAL NOT NULL,
                    method     TEXT NOT NULL,
                    details    TEXT NOT NULL,
                    status     TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL
                );
                """
            )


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
    impossible, even if the user taps the button ten times."""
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


def referral_count(user_id: int) -> int:
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM users WHERE referred_by = ?", (user_id,)
        ).fetchone()
        return row["c"]


def create_withdrawal(user_id: int, method: str, details: str):
    """Deduct the user's full balance and file a pending withdrawal.

    Returns (withdrawal_id, points, naira) or None if balance is too low.
    Everything happens in one transaction, so points can never be spent twice.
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


def get_withdrawal(withdrawal_id: int):
    with closing(_connect()) as conn:
        return conn.execute(
            "SELECT w.*, u.username, u.first_name FROM withdrawals w"
            " JOIN users u ON u.telegram_id = w.user_id WHERE w.id = ?",
            (withdrawal_id,),
        ).fetchone()


def pending_withdrawals():
    with closing(_connect()) as conn:
        return conn.execute(
            "SELECT w.*, u.username, u.first_name FROM withdrawals w"
            " JOIN users u ON u.telegram_id = w.user_id"
            " WHERE w.status = 'pending' ORDER BY w.id"
        ).fetchall()


def settle_withdrawal(withdrawal_id: int, new_status: str) -> bool:
    """Mark a pending withdrawal paid/rejected. On reject, refund the points.
    Returns False if it was already settled (no double refunds)."""
    with closing(_connect()) as conn:
        with conn:
            row = conn.execute(
                "SELECT user_id, points, status FROM withdrawals WHERE id = ?",
                (withdrawal_id,),
            ).fetchone()
            if row is None or row["status"] != "pending":
                return False
            conn.execute(
                "UPDATE withdrawals SET status = ? WHERE id = ?",
                (new_status, withdrawal_id),
            )
            if new_status == "rejected":
                conn.execute(
                    "UPDATE users SET points = points + ? WHERE telegram_id = ?",
                    (row["points"], row["user_id"]),
                )
        return True


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def naira_for(points: int) -> float:
    return points * REWARD_NAIRA_PER_500 / 500


def fmt_naira(amount: float) -> str:
    if amount == int(amount):
        return f"₦{int(amount):,}"
    return f"₦{amount:,.2f}"


def balance_line(user_id: int) -> str:
    user = get_user(user_id)
    points = user["points"] if user else 0
    return f"💰 Balance: *{points} points* (≈ {fmt_naira(naira_for(points))})"


def main_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📋 Tasks", callback_data="menu:tasks")],
            [
                InlineKeyboardButton("💰 My Balance", callback_data="menu:balance"),
                InlineKeyboardButton("🎁 Withdraw", callback_data="menu:withdraw"),
            ],
            [InlineKeyboardButton("🔗 Invite Friends", callback_data="menu:invite")],
        ]
    )


def back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("⬅️ Main Menu", callback_data="menu:main")]]
    )


def tasks_kb(user_id: int) -> InlineKeyboardMarkup:
    ch = "✅" if task_done(user_id, "channel") else "👉"
    wa = "✅" if task_done(user_id, "whatsapp") else "👉"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(
                f"{ch} Join Telegram Channel — {POINTS_CHANNEL} pts",
                callback_data="task:channel")],
            [InlineKeyboardButton(
                f"{wa} Join WhatsApp Group — {POINTS_WHATSAPP} pts",
                callback_data="task:whatsapp")],
            [InlineKeyboardButton(
                f"📅 Daily Check-in — {POINTS_CHECKIN} pts",
                callback_data="task:checkin")],
            [InlineKeyboardButton("⬅️ Main Menu", callback_data="menu:main")],
        ]
    )


def admin_kb(withdrawal_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("Paid ✅", callback_data=f"adm:paid:{withdrawal_id}"),
            InlineKeyboardButton("Reject ❌", callback_data=f"adm:reject:{withdrawal_id}"),
        ]]
    )


async def _show_main_menu(query, user_id: int) -> None:
    await query.edit_message_text(
        f"SID-UPDATE 💥 — Main Menu\n\n{balance_line(user_id)}\n\nWetin you wan do?",
        reply_markup=main_menu_kb(),
        parse_mode="Markdown",
    )


# ---------------------------------------------------------------------------
# /start (with referral deep-link support)
# ---------------------------------------------------------------------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tg_user = update.effective_user

    # Referral: /start ref_<telegram_id of the referrer>
    referred_by = None
    if context.args and context.args[0].startswith("ref_"):
        try:
            candidate = int(context.args[0][4:])
        except ValueError:
            candidate = None
        # No self-referral, and the referrer must be a real registered user.
        if candidate and candidate != tg_user.id and get_user(candidate):
            referred_by = candidate

    is_new = register_user(tg_user.id, tg_user.username, tg_user.first_name,
                           referred_by)

    if is_new and referred_by:
        add_points(referred_by, POINTS_REFERRAL)
        try:
            await context.bot.send_message(
                referred_by,
                f"🎉 New referral! {tg_user.first_name} just joined through your "
                f"link. You don earn *{POINTS_REFERRAL} points* 💥",
                parse_mode="Markdown",
            )
        except Exception:  # referrer may have blocked the bot; not fatal
            logger.info("Could not notify referrer %s", referred_by)

    await update.message.reply_text(
        "Welcome to *SID-UPDATE Airdrop Bot* 💥\n\n"
        "Do small tasks, earn points, and withdraw real rewards "
        "(airtime, data or cash). Payouts na every Friday, after admin "
        "don check am.\n\n"
        f"{balance_line(tg_user.id)}",
        reply_markup=main_menu_kb(),
        parse_mode="Markdown",
    )


# ---------------------------------------------------------------------------
# Menu + task callbacks
# ---------------------------------------------------------------------------

async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    data = query.data

    if data == "menu:main":
        await _show_main_menu(query, user_id)

    elif data == "menu:tasks":
        await query.edit_message_text(
            "📋 *Tasks* — do am, earn points 💥\n\n"
            f"• Join our Telegram channel — {POINTS_CHANNEL} pts\n"
            f"• Join our WhatsApp group — {POINTS_WHATSAPP} pts\n"
            f"• Invite friends — {POINTS_REFERRAL} pts per friend\n"
            f"• Daily check-in — {POINTS_CHECKIN} pts every day",
            reply_markup=tasks_kb(user_id),
            parse_mode="Markdown",
        )

    elif data == "menu:balance":
        refs = referral_count(user_id)
        await query.edit_message_text(
            "💰 *My Balance*\n\n"
            f"{balance_line(user_id)}\n"
            f"👥 Friends invited: {refs}\n\n"
            f"Minimum withdrawal na {MIN_WITHDRAW_POINTS} points "
            f"(= {fmt_naira(naira_for(MIN_WITHDRAW_POINTS))}).",
            reply_markup=back_kb(),
            parse_mode="Markdown",
        )

    elif data == "menu:invite":
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start=ref_{user_id}"
        refs = referral_count(user_id)
        await query.edit_message_text(
            "🔗 *Invite Friends*\n\n"
            f"Share your link. For every friend wey start the bot through "
            f"am, you earn *{POINTS_REFERRAL} points* 💥\n\n"
            f"Your link:\n{link}\n\n"
            f"👥 Friends invited so far: {refs}",
            reply_markup=back_kb(),
            parse_mode="Markdown",
        )

    elif data == "menu:withdraw":
        user = get_user(user_id)
        points = user["points"] if user else 0
        if points < MIN_WITHDRAW_POINTS:
            await query.edit_message_text(
                f"🎁 Withdraw\n\nYour balance na *{points} points*. "
                f"You need *{MIN_WITHDRAW_POINTS - points} more points* to "
                f"reach the {MIN_WITHDRAW_POINTS}-point minimum.\n\n"
                "Do more tasks, check in daily, invite friends 💪",
                reply_markup=back_kb(),
                parse_mode="Markdown",
            )
        else:
            kb = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("📱 Airtime", callback_data="wd:airtime")],
                    [InlineKeyboardButton("📶 Data", callback_data="wd:data")],
                    [InlineKeyboardButton("🏦 Bank Transfer", callback_data="wd:bank")],
                    [InlineKeyboardButton("⬅️ Main Menu", callback_data="menu:main")],
                ]
            )
            await query.edit_message_text(
                f"🎁 Withdraw *{points} points* "
                f"(≈ {fmt_naira(naira_for(points))})\n\n"
                "How you wan collect am?",
                reply_markup=kb,
                parse_mode="Markdown",
            )

    elif data == "task:channel":
        await _handle_channel_task(query, context, user_id)

    elif data == "task:whatsapp":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("💬 Open WhatsApp Group",
                                      url=WHATSAPP_GROUP_LINK)],
                [InlineKeyboardButton("✅ I Have Joined", callback_data="wa:claim")],
                [InlineKeyboardButton("⬅️ Tasks", callback_data="menu:tasks")],
            ]
        )
        await query.edit_message_text(
            f"💬 *Join the SID-UPDATE WhatsApp group* — {POINTS_WHATSAPP} pts\n\n"
            "Tap the button to join, come back, then tap ✅ I Have Joined.",
            reply_markup=kb,
            parse_mode="Markdown",
        )

    elif data == "wa:claim":
        # NOTE: WhatsApp membership cannot be verified by a Telegram bot.
        # This task is trust-based by design: the claim button awards on tap.
        if try_award_task(user_id, "whatsapp", POINTS_WHATSAPP):
            await query.edit_message_text(
                f"✅ Sharp! *{POINTS_WHATSAPP} points* don land for the "
                f"WhatsApp task.\n\n{balance_line(user_id)}",
                reply_markup=tasks_kb(user_id),
                parse_mode="Markdown",
            )
        else:
            await query.answer("You don collect this one already ✅",
                               show_alert=True)

    elif data == "task:checkin":
        if try_checkin(user_id):
            await query.answer(
                f"📅 Check-in done! +{POINTS_CHECKIN} points 💥",
                show_alert=True)
        else:
            await query.answer("You don check in today already. Come back "
                               "tomorrow 👋", show_alert=True)

    elif data.startswith("adm:"):
        await _handle_admin_action(query, context, data)


async def _handle_channel_task(query, context, user_id: int) -> None:
    if task_done(user_id, "channel"):
        await query.answer("You don collect this one already ✅", show_alert=True)
        return
    try:
        member = await context.bot.get_chat_member(CHANNEL_USERNAME, user_id)
        is_member = member.status in (
            ChatMemberStatus.MEMBER,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.OWNER,
        )
    except Exception:
        # Usually means the bot is not an admin in the channel yet, so
        # Telegram will not let it check membership. Fail soft.
        logger.exception("Membership check failed for user %s", user_id)
        await query.answer(
            "I never fit check your membership now. Try again later 🙏",
            show_alert=True)
        return

    if not is_member:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📢 Join Channel", url=CHANNEL_LINK)],
                [InlineKeyboardButton("✅ Verify", callback_data="task:channel")],
                [InlineKeyboardButton("⬅️ Tasks", callback_data="menu:tasks")],
            ]
        )
        await query.edit_message_text(
            f"📢 *Join {CHANNEL_USERNAME}* — {POINTS_CHANNEL} pts\n\n"
            "You never join yet. Join the channel, come back, tap ✅ Verify.",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return

    if try_award_task(user_id, "channel", POINTS_CHANNEL):
        await query.edit_message_text(
            f"✅ Confirmed! *{POINTS_CHANNEL} points* don land for joining "
            f"the channel.\n\n{balance_line(user_id)}",
            reply_markup=tasks_kb(user_id),
            parse_mode="Markdown",
        )


# ---------------------------------------------------------------------------
# Withdraw conversation
# ---------------------------------------------------------------------------

async def withdraw_method(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id

    user = get_user(user_id)
    if not user or user["points"] < MIN_WITHDRAW_POINTS:
        await query.edit_message_text(
            "Your balance never reach the minimum again. Do more tasks first 💪",
            reply_markup=back_kb(),
        )
        return ConversationHandler.END

    method = query.data.split(":", 1)[1]  # airtime | data | bank
    context.user_data["wd_method"] = method

    if method in ("airtime", "data"):
        label = "airtime" if method == "airtime" else "data"
        await query.edit_message_text(
            f"📱 Send the *phone number* wey go receive the {label}:",
            parse_mode="Markdown",
        )
        return WD_PHONE

    await query.edit_message_text("🏦 Send your *bank name*:", parse_mode="Markdown")
    return WD_BANK_NAME


async def withdraw_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    phone = update.message.text.strip()
    if len(phone) < 7:
        await update.message.reply_text(
            "That number look short o. Send the full phone number:")
        return WD_PHONE
    context.user_data["wd_details"] = f"Phone: {phone}"
    return await _finish_withdrawal(update, context)


async def withdraw_bank_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["wd_bank"] = update.message.text.strip()
    await update.message.reply_text("Now send your *account number*:",
                                    parse_mode="Markdown")
    return WD_BANK_NUMBER


async def withdraw_bank_number(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    number = update.message.text.strip()
    if len(number) < 8:
        await update.message.reply_text(
            "That account number look short o. Send am again:")
        return WD_BANK_NUMBER
    context.user_data["wd_number"] = number
    await update.message.reply_text("Last one — send the *account name*:",
                                    parse_mode="Markdown")
    return WD_BANK_ACCT_NAME


async def withdraw_bank_acct_name(update: Update,
                                  context: ContextTypes.DEFAULT_TYPE) -> int:
    name = update.message.text.strip()
    context.user_data["wd_details"] = (
        f"Bank: {context.user_data.get('wd_bank', '')}\n"
        f"Account Number: {context.user_data.get('wd_number', '')}\n"
        f"Account Name: {name}"
    )
    return await _finish_withdrawal(update, context)


async def _finish_withdrawal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id
    method = context.user_data.get("wd_method", "")
    details = context.user_data.get("wd_details", "")
    context.user_data.clear()

    result = create_withdrawal(user_id, method, details)
    if result is None:
        await update.message.reply_text(
            "Your balance never reach the minimum. Do more tasks first 💪",
            reply_markup=main_menu_kb())
        return ConversationHandler.END

    wid, points, naira = result
    method_label = {"airtime": "📱 Airtime", "data": "📶 Data",
                    "bank": "🏦 Bank Transfer"}.get(method, method)

    await update.message.reply_text(
        f"✅ Withdrawal request *#{wid}* don submit!\n\n"
        f"{points} points (≈ {fmt_naira(naira)}) — {method_label}\n"
        f"{details}\n\n"
        "Admin go check am. Payouts na every Friday 💥",
        reply_markup=main_menu_kb(),
        parse_mode="Markdown",
    )

    # Notify the admin with one-tap Paid / Reject buttons.
    if ADMIN_ID:
        tg_user = update.effective_user
        who = f"@{tg_user.username}" if tg_user.username else tg_user.first_name
        try:
            await context.bot.send_message(
                ADMIN_ID,
                f"🎁 *New withdrawal #{wid}*\n\n"
                f"User: {who} (ID: {user_id})\n"
                f"Amount: {points} points (≈ {fmt_naira(naira)})\n"
                f"Method: {method_label}\n"
                f"{details}",
                reply_markup=admin_kb(wid),
                parse_mode="Markdown",
            )
        except Exception:
            logger.exception("Could not notify admin about withdrawal %s", wid)

    return ConversationHandler.END


async def withdraw_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    if update.callback_query:
        await update.callback_query.answer()
        await _show_main_menu(update.callback_query, update.effective_user.id)
    else:
        await update.message.reply_text("Withdrawal cancelled.",
                                        reply_markup=main_menu_kb())
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Admin: paid / reject buttons, /admin, /stats
# ---------------------------------------------------------------------------

async def _handle_admin_action(query, context, data: str) -> None:
    if query.from_user.id != ADMIN_ID:
        await query.answer("Na admin work be this o 😄", show_alert=True)
        return

    _, action, wid_str = data.split(":")
    wid = int(wid_str)
    row = get_withdrawal(wid)
    if row is None:
        await query.answer("Request no dey again.", show_alert=True)
        return

    new_status = "paid" if action == "paid" else "rejected"
    if not settle_withdrawal(wid, new_status):
        await query.answer("This one don settle already.", show_alert=True)
        return

    emoji = "✅ PAID" if new_status == "paid" else "❌ REJECTED (points refunded)"
    try:
        await query.edit_message_text(
            f"🎁 Withdrawal #{wid} — {emoji}\n\n"
            f"User ID: {row['user_id']}\n"
            f"Amount: {row['points']} points (≈ {fmt_naira(row['naira'])})\n"
            f"Method: {row['method']}\n{row['details']}"
        )
    except Exception:
        pass  # message may be from /admin list; the DB update already landed

    try:
        if new_status == "paid":
            await context.bot.send_message(
                row["user_id"],
                f"🎉 Your withdrawal #{wid} don land! "
                f"{fmt_naira(row['naira'])} don pay. Thank you for being "
                "part of SID-UPDATE 💥")
        else:
            await context.bot.send_message(
                row["user_id"],
                f"❌ Your withdrawal #{wid} no go through, and your "
                f"{row['points']} points don return to your balance. "
                "Check your details and try again 🙏")
    except Exception:
        logger.info("Could not notify user %s about withdrawal %s",
                    row["user_id"], wid)


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != ADMIN_ID:
        return
    rows = pending_withdrawals()
    if not rows:
        await update.message.reply_text("No pending withdrawals. All clear ✅")
        return

    lines = [f"🎁 *Pending withdrawals: {len(rows)}*\n"]
    buttons = []
    for r in rows:
        who = f"@{r['username']}" if r["username"] else r["first_name"]
        lines.append(
            f"#{r['id']} — {who} — {r['points']} pts "
            f"(≈ {fmt_naira(r['naira'])}) — {r['method']}\n{r['details']}\n")
        buttons.append([
            InlineKeyboardButton(f"#{r['id']} Paid ✅",
                                 callback_data=f"adm:paid:{r['id']}"),
            InlineKeyboardButton(f"#{r['id']} Reject ❌",
                                 callback_data=f"adm:reject:{r['id']}"),
        ])
    await update.message.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode="Markdown",
    )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != ADMIN_ID:
        return
    with closing(_connect()) as conn:
        users = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        points = conn.execute(
            "SELECT COALESCE(SUM(points), 0) AS s FROM users").fetchone()["s"]
        pending = conn.execute(
            "SELECT COUNT(*) AS c FROM withdrawals WHERE status = 'pending'"
        ).fetchone()["c"]
    await update.message.reply_text(
        "📊 *SID-UPDATE Bot Stats*\n\n"
        f"👥 Total users: {users}\n"
        f"💰 Points outstanding: {points} (≈ {fmt_naira(naira_for(points))})\n"
        f"🎁 Pending withdrawals: {pending}",
        parse_mode="Markdown",
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.exception("Error while handling an update", exc_info=context.error)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit(
            "BOT_TOKEN no dey set. Copy .env.example to .env and fill am in.")
    if not ADMIN_ID:
        logger.warning("ADMIN_ID no dey set — admin features go dey off.")

    init_db()
    # Generous timeouts: the network fit slow small, default timeouts too tight.
    request = HTTPXRequest(connect_timeout=30, read_timeout=30,
                           write_timeout=30, pool_timeout=30)
    get_updates_request = HTTPXRequest(connect_timeout=30, read_timeout=60,
                                       write_timeout=30, pool_timeout=30)
    app = (Application.builder().token(BOT_TOKEN)
           .request(request).get_updates_request(get_updates_request)
           .build())

    withdraw_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(withdraw_method, pattern=r"^wd:")],
        states={
            WD_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND,
                                      withdraw_phone)],
            WD_BANK_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND,
                                          withdraw_bank_name)],
            WD_BANK_NUMBER: [MessageHandler(filters.TEXT & ~filters.COMMAND,
                                            withdraw_bank_number)],
            WD_BANK_ACCT_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND,
                                               withdraw_bank_acct_name)],
        },
        fallbacks=[
            CommandHandler("cancel", withdraw_cancel),
            CallbackQueryHandler(withdraw_cancel, pattern=r"^menu:main$"),
        ],
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(withdraw_conv)          # before the general callback handler
    app.add_handler(CallbackQueryHandler(menu_callback))
    app.add_error_handler(error_handler)

    logger.info("SID-UPDATE bot don start 💥 (long-polling)")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
