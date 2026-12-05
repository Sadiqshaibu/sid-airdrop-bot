#!/usr/bin/env python3
"""
SID-UPDATE Airdrop — combined launcher for deployment 💥

Runs BOTH parts of the project as ONE service (e.g. one Render free
web service):

  1. The Telegram Mini App server (../miniapp/webapp_server.py),
     imported in-process through its create_app() factory and served
     by aiohttp on $PORT (default 8080). A GET /health route is added
     here (webapp_server.py is not modified) for keep-alive pingers.

  2. The Telegram bot (../bot.py) in long-polling mode, run as a
     MANAGED SUBPROCESS. Why not import it? bot.main() builds its own
     Application and calls the blocking run_polling(), which owns the
     event loop and signal handling — it cannot share aiohttp's loop
     cleanly. A subprocess is simpler and more reliable: if the bot
     exits for any reason, this launcher restarts it after a short
     pause, and when the service shuts down the bot is stopped too.

Both parts read the same ../.env (real environment variables win) and
share the same ../bot.db, exactly as when run separately.

IMPORTANT — proxy sanitization: this must happen BEFORE anything
imports httpx/telegram code (and the bot subprocess inherits this
environment). Some hosts (including Rafael's VM) export a NO_PROXY
value containing unbracketed IPv6 entries that make httpx crash with
"Invalid port" errors. We pin NO_PROXY/no_proxy to plain localhost
values; the actual HTTP(S)_PROXY settings are left untouched.

Run:  python deploy/run_all.py
"""

import os

# --- Proxy sanitization FIRST, before any other imports that matter. ---
os.environ["NO_PROXY"] = "localhost,127.0.0.1"
os.environ["no_proxy"] = "localhost,127.0.0.1"

import logging
import signal
import subprocess
import sys
import threading
import time

# ---------------------------------------------------------------------------
# Paths — everything is resolved from this file's location, so the
# launcher works from any working directory.
# ---------------------------------------------------------------------------

DEPLOY_DIR = os.path.dirname(os.path.abspath(__file__))       # .../deploy
BOT_DIR = os.path.dirname(DEPLOY_DIR)                         # project root
MINIAPP_DIR = os.path.join(BOT_DIR, "miniapp")
BOT_PY = os.path.join(BOT_DIR, "bot.py")

sys.path.insert(0, MINIAPP_DIR)

from aiohttp import web  # noqa: E402

import webapp_server  # noqa: E402  (../miniapp/webapp_server.py)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("sid-update-run-all")

PORT = webapp_server.PORT  # $PORT or 8080, same rule as webapp_server

BOT_RESTART_DELAY = 5  # seconds to wait before restarting a dead bot

# ---------------------------------------------------------------------------
# Bot subprocess supervisor
# ---------------------------------------------------------------------------

_stop = threading.Event()
_bot_proc = None  # subprocess.Popen, guarded by _bot_lock
_bot_lock = threading.Lock()


def _bot_supervisor() -> None:
    """Keep bot.py alive: start it, wait, restart if it exits."""
    global _bot_proc
    while not _stop.is_set():
        logger.info("Starting bot subprocess: %s", BOT_PY)
        env = dict(os.environ)  # inherits sanitized NO_PROXY + real env
        try:
            proc = subprocess.Popen(
                [sys.executable, BOT_PY],
                cwd=BOT_DIR,
                env=env,
            )
        except Exception:
            logger.exception("Bot subprocess failed to start; retrying "
                             "in %ss", BOT_RESTART_DELAY)
            _stop.wait(BOT_RESTART_DELAY)
            continue
        with _bot_lock:
            _bot_proc = proc
        return_code = proc.wait()
        with _bot_lock:
            _bot_proc = None
        if _stop.is_set():
            logger.info("Bot subprocess stopped (shutdown).")
            break
        logger.warning("Bot subprocess exited with code %s; restarting "
                       "in %ss", return_code, BOT_RESTART_DELAY)
        _stop.wait(BOT_RESTART_DELAY)


def _stop_bot() -> None:
    """Terminate the bot subprocess, if running. Idempotent."""
    _stop.set()
    with _bot_lock:
        proc = _bot_proc
    if proc is not None and proc.poll() is None:
        logger.info("Stopping bot subprocess (pid %s)…", proc.pid)
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


# ---------------------------------------------------------------------------
# Web app — reuse the Mini App server's factory, add /health here so
# webapp_server.py itself stays untouched. (Its auth middleware only
# guards /api/ paths, so /health is public, as a health check must be.)
# ---------------------------------------------------------------------------

async def health(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "service": "sid-airdrop"})


def build_web_app() -> web.Application:
    app = webapp_server.create_app()
    app.router.add_get("/health", health)

    async def _on_cleanup(_app: web.Application) -> None:
        _stop_bot()

    app.on_cleanup.append(_on_cleanup)
    return app


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    supervisor = threading.Thread(target=_bot_supervisor, daemon=True,
                                  name="bot-supervisor")
    supervisor.start()

    # If we get SIGTERM/SIGINT, aiohttp's run_app handles its own
    # graceful shutdown; on_cleanup above stops the bot subprocess.
    web.run_app(build_web_app(), host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()
