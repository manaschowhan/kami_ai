"""
⛩️ KamiAI Web App

Fixes applied:
  - Sessions no longer store Discord access_token on disk (security)
  - CORS falls back to same-origin ("") instead of wildcard "*"
  - ask_groq / casual_response use async wrappers (non-blocking event loop)
  - detect_and_translate fast-path skips LLM for English messages
  - Rate limiter keyed purely on client IP (not user-controlled session_id)
  - In-memory cache for tickets & warnings (no per-request disk reads)
  - broadcast messages sanitized against @everyone / @here injection
  - Chat history evicts oldest session at insertion time (bounded memory)
  - Startup logging via Python logging module instead of bare print()
  - OWNER_DISCORD_ID from env
  - Session expiry cleanup preserved; access_token never written to disk
"""
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import *

import json
import asyncio
import logging
import secrets
import time
import datetime
import httpx
from collections import defaultdict

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

from core.ai import (
    detect_and_translate, is_casual, detect_genre,
    ask_groq_async, casual_response_async, cache_clear,
    sanitize_broadcast,
)
from core.anilist import (
    get_trending_anime, get_top_anime, get_genre_anime,
    get_current_season, get_todays_schedule,
    build_context, fetch_anime_image,
    get_anime_news, get_latest_chapters, get_crunchyroll_episodes,
    get_character_info, get_upcoming_anime,
)

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("kamai.web")

log.info("⛩️  KamiAI Web — API-only mode (AniList + Jikan + Groq)")

# ── App setup ─────────────────────────────────────────────────────────────────
app = FastAPI()

# FIX: No wildcard CORS.
# If ALLOWED_ORIGINS is not set, we use "" (same-origin only) instead of "*".
# Set ALLOWED_ORIGINS=https://your-domain.com in Railway Variables.
_raw_origins = os.getenv("ALLOWED_ORIGINS", "").split(",")
ALLOWED_ORIGINS = [o.strip() for o in _raw_origins if o.strip()]
if not ALLOWED_ORIGINS:
    log.warning("ALLOWED_ORIGINS not set — CORS restricted to same-origin only")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS or [],   # empty list = same-origin only
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
    allow_credentials=True,
)

# ── File paths ────────────────────────────────────────────────────────────────
DATA_DIR           = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
CONFIGS_FILE       = os.path.join(DATA_DIR, "server_configs.json")
BLACKLIST_FILE     = os.path.join(DATA_DIR, "blacklist.json")
ANNOUNCEMENTS_FILE = os.path.join(DATA_DIR, "announcements.json")
VIP_FILE           = os.path.join(DATA_DIR, "vip_users.json")
MAINTENANCE_FILE   = os.path.join(DATA_DIR, "maintenance.json")
SUPPORT_FILE       = os.path.join(DATA_DIR, "support_tickets.json")
BROADCAST_FILE     = os.path.join(DATA_DIR, "broadcast.json")
WATCHLIST_FILE     = os.path.join(DATA_DIR, "watchlists.json")
BOT_STATS_FILE     = os.path.join(DATA_DIR, "bot_stats.json")
SESSIONS_FILE      = os.path.join(DATA_DIR, "sessions.json")
WARNINGS_FILE      = os.path.join(DATA_DIR, "warnings.json")
TICKETS_FILE       = os.path.join(DATA_DIR, "tickets.json")

os.makedirs(DATA_DIR, exist_ok=True)

# ── Owner Discord ID from env ─────────────────────────────────────────────────
OWNER_DISCORD_ID = os.getenv("OWNER_DISCORD_ID", ADMIN_IDS[0] if ADMIN_IDS else "")


def load_json_file(path, default):
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        log.error("Failed to load %s: %s", path, e)
    return default


def save_json_file(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        log.error("Failed to save %s: %s", path, e)
        return False


# ── In-memory state ───────────────────────────────────────────────────────────
chat_histories: dict[str, list]   = {}
chat_logs:      list[dict]        = []
active_users:   dict[str, str]    = {}
support_cooldowns: dict[str, float] = {}

# FIX: Rate limit keyed only by client IP — not by user-supplied session_id.
# Previously f"{client_id}:{session_id}" where session_id came from request body,
# meaning a crafted session_id could break another user's rate limiting.
web_rate_limits: dict[str, list[float]] = defaultdict(list)
WEB_RATE_MAX    = 10
WEB_RATE_WINDOW = 30

# ── Persistent data loaded once at startup ────────────────────────────────────
server_configs   = load_json_file(CONFIGS_FILE,       {})
blacklisted      = load_json_file(BLACKLIST_FILE,      {"words": [], "users": []})
announcements    = load_json_file(ANNOUNCEMENTS_FILE,  [])
vip_users        = load_json_file(VIP_FILE,            [])
maintenance_mode = load_json_file(MAINTENANCE_FILE,    {
    "enabled": False,
    "message": "KamiAI is under maintenance. Back soon! ⛩️"
})
bot_stats        = load_json_file(BOT_STATS_FILE, {
    "total_messages": 0,
    "start_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
})

# FIX: In-memory caches for tickets and warnings (no per-request disk reads)
_warnings_cache: dict = load_json_file(WARNINGS_FILE, {})
_tickets_cache:  dict = load_json_file(TICKETS_FILE,  {})

# FIX: Sessions loaded from disk — but access_token is NEVER written to disk.
# We store it only in the in-memory sessions dict for the lifetime of the process.
_raw_sessions: dict = load_json_file(SESSIONS_FILE, {})
sessions: dict[str, dict] = _raw_sessions   # access_token fields were never saved

log.info("💾 Loaded %d server configs", len(server_configs))
log.info("🚫 Loaded %d blacklisted words", len(blacklisted.get("words", [])))
log.info("🔐 Loaded %d persisted sessions", len(sessions))
log.info("📊 Bot stats: %d messages since %s",
         bot_stats.get("total_messages", 0), bot_stats.get("start_time"))


def _get_client_ip(request: Request) -> str:
    """
    Get a stable client IP for rate limiting.
    Uses X-Forwarded-For safely — takes only the first (leftmost) IP.
    """
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        ip = forwarded.split(",")[0].strip()
        if ip:
            return ip
    return request.client.host if request.client else "unknown"


# ── Startup ───────────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup():
    asyncio.create_task(_cleanup_loop())
    asyncio.create_task(_persist_stats_loop())
    asyncio.create_task(_persist_sessions_loop())


async def _cleanup_loop():
    """Prevent unbounded memory growth. Runs every hour."""
    while True:
        await asyncio.sleep(3600)
        now = time.time()

        for key in list(web_rate_limits.keys()):
            web_rate_limits[key] = [t for t in web_rate_limits[key] if now - t < WEB_RATE_WINDOW]
            if not web_rate_limits[key]:
                del web_rate_limits[key]

        for ip in list(support_cooldowns.keys()):
            if now - support_cooldowns[ip] > 600:
                del support_cooldowns[ip]

        # FIX: Also cap chat_histories at insertion time (see /chat handler),
        # but clean up stragglers here too.
        if len(chat_histories) > 500:
            for k in list(chat_histories.keys())[:100]:
                del chat_histories[k]
                active_users.pop(k, None)

        while len(chat_logs) > 500:
            chat_logs.pop(0)

        # Evict sessions older than 24h
        cutoff = now - 86400
        expired = [k for k, v in list(sessions.items()) if v.get("_ts", now) < cutoff]
        for k in expired:
            del sessions[k]
        if expired:
            _save_sessions_to_disk()
            log.info("🧹 Evicted %d expired sessions", len(expired))

        cache_clear()
        log.info("🧹 Cleanup done. Chat sessions: %d, Logs: %d", len(chat_histories), len(chat_logs))


def _save_sessions_to_disk():
    """
    FIX: Strip access_token before writing sessions to disk.
    The token is only needed for the current process lifetime; we never
    want it stored in plaintext on the filesystem.
    """
    safe = {
        token: {k: v for k, v in data.items() if k != "access_token"}
        for token, data in sessions.items()
    }
    save_json_file(SESSIONS_FILE, safe)


async def _persist_stats_loop():
    while True:
        await asyncio.sleep(300)
        save_json_file(BOT_STATS_FILE, bot_stats)


async def _persist_sessions_loop():
    while True:
        await asyncio.sleep(120)
        _save_sessions_to_disk()


# ── Rate limiter ──────────────────────────────────────────────────────────────
def is_rate_limited(ip: str) -> bool:
    now = time.time()
    web_rate_limits[ip] = [t for t in web_rate_limits[ip] if now - t < WEB_RATE_WINDOW]
    if len(web_rate_limits[ip]) >= WEB_RATE_MAX:
        return True
    web_rate_limits[ip].append(now)
    return False


# ── Discord OAuth helpers ─────────────────────────────────────────────────────
DISCORD_API = "https://discord.com/api/v10"


def get_oauth_url(state: str) -> str:
    from urllib.parse import quote
    return (
        f"https://discord.com/api/oauth2/authorize"
        f"?client_id={DISCORD_CLIENT_ID}"
        f"&redirect_uri={quote(DISCORD_REDIRECT_URI, safe='')}"
        f"&response_type=code"
        f"&scope=identify%20guilds"
        f"&state={state}"
    )


async def exchange_code(code: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(
                f"{DISCORD_API}/oauth2/token",
                data={
                    "client_id":     DISCORD_CLIENT_ID,
                    "client_secret": DISCORD_CLIENT_SECRET,
                    "grant_type":    "authorization_code",
                    "code":          code,
                    "redirect_uri":  DISCORD_REDIRECT_URI,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            return r.json()
    except httpx.TimeoutException:
        log.warning("Discord OAuth timeout")
        return {"error": "timeout"}
    except Exception as e:
        log.error("Discord OAuth error: %s", e)
        return {"error": str(e)}


async def get_discord_user(access_token: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(
                f"{DISCORD_API}/users/@me",
                headers={"Authorization": f"Bearer {access_token}"}
            )
            return r.json()
    except Exception as e:
        log.error("Discord user fetch error: %s", e)
        return {}


async def get_discord_guilds(access_token: str) -> list:
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(
                f"{DISCORD_API}/users/@me/guilds",
                headers={"Authorization": f"Bearer {access_token}"}
            )
            return r.json() if r.status_code == 200 else []
    except Exception as e:
        log.error("Discord guilds fetch error: %s", e)
        return []


def get_session(request: Request) -> dict | None:
    token = request.cookies.get("kami_session")
    if token and token in sessions:
        return sessions[token]
    return None


def is_admin(user: dict | None) -> bool:
    return bool(user and str(user.get("id")) in ADMIN_IDS)


# ── Static page helper ────────────────────────────────────────────────────────
def read_static(filename: str) -> str:
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base_dir, "static", filename)
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


# ═════════════════════════════════════════════════════════════════════════════
# Routes — Pages
# ═════════════════════════════════════════════════════════════════════════════
@app.get("/", response_class=HTMLResponse)
async def home():
    return read_static("landing.html")

@app.get("/chat", response_class=HTMLResponse)
async def chat_page():
    return read_static("index.html")

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    if not get_session(request):
        return RedirectResponse(url="/auth/login")
    return read_static("dashboard.html")

@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return RedirectResponse(url="/dashboard")
    return read_static("admin.html")


# ═════════════════════════════════════════════════════════════════════════════
# Routes — Chat
# ═════════════════════════════════════════════════════════════════════════════
@app.post("/chat")
async def chat(request: Request):
    data       = await request.json()
    question   = data.get("message", "").strip()
    session_id = data.get("session_id", "default")[:50]

    if not question:
        return JSONResponse({"error": "Empty message"}, status_code=400)
    if len(question) > 500:
        return JSONResponse({
            "answer": "⚠️ Message too long! Keep it under 500 characters ⛩️",
            "image_url": None, "chart_data": None, "schedule_data": None
        }, status_code=400)

    # FIX: Rate limit by IP only — session_id is user-supplied and untrustworthy
    client_ip = _get_client_ip(request)
    if is_rate_limited(client_ip):
        return JSONResponse({
            "answer": "⏳ Slow down nakama! Too many requests. Try again in 30 seconds! ⛩️",
            "image_url": None, "chart_data": None, "schedule_data": None
        }, status_code=429)

    if maintenance_mode["enabled"]:
        return JSONResponse({
            "answer": f"🔧 {maintenance_mode['message']}",
            "image_url": None, "chart_data": None, "schedule_data": None
        })

    for word in blacklisted.get("words", []):
        if word.lower() in question.lower():
            return JSONResponse({
                "answer": "⚠️ Your message contains restricted content!",
                "image_url": None, "chart_data": None, "schedule_data": None
            })

    # FIX: Cap chat_histories at insertion time so we never hold >500 sessions
    # between hourly cleanup runs.
    if session_id not in chat_histories:
        if len(chat_histories) >= 500:
            oldest = next(iter(chat_histories))
            del chat_histories[oldest]
            active_users.pop(oldest, None)
        chat_histories[session_id] = []
    history = chat_histories[session_id]

    image_url     = None
    chart_data    = None
    schedule_data = None

    # FIX: detect_and_translate now fast-paths English via ASCII ratio check,
    # so this call is cheap for the vast majority of messages.
    user_language, english_q, _ = detect_and_translate(question)

    # ── Schedule ──
    schedule_kw = ["airing today", "today's anime", "what's airing", "schedule", "airing now", "what anime today"]
    if any(kw in english_q.lower() for kw in schedule_kw):
        day, schedule = await get_todays_schedule()
        if schedule:
            schedule_data = {"day": day, "anime": schedule}
            answer = f"📅 Here's what's airing this {day}, nakama! {len(schedule)} anime today! ⛩️🔥"
        else:
            answer = "Gomen nasai! 😅 Schedule service temporarily unavailable. Try again soon! ⛩️"

    # ── Top rated ──
    elif any(kw in english_q.lower() for kw in ["top rated", "highest rated", "best anime ever", "top 10 anime"]):
        top_list = await get_top_anime(15)
        context  = [
            f"Title: {(a.get('title', {}).get('english') or a.get('title', {}).get('romaji', '?'))}\n"
            f"Score: {round(a['averageScore'] / 10, 1) if a.get('averageScore') else 'N/A'}/10\n"
            f"Genres: {', '.join(a.get('genres', [])[:3])}"
            for a in top_list
        ]
        # FIX: non-blocking async call — doesn't block other requests during Groq round-trip
        answer = await ask_groq_async(question, context, history, user_language)

    # ── Genre recommendation ──
    elif any(kw in english_q.lower() for kw in ["recommend", "suggestion", "what should i watch"]):
        genre = detect_genre(english_q)
        if genre:
            anime_list = await get_genre_anime(genre, 10)
            context = [
                f"Title: {(a.get('title', {}).get('english') or a.get('title', {}).get('romaji', '?'))}\n"
                f"Score: {round(a['averageScore'] / 10, 1) if a.get('averageScore') else 'N/A'}/10\n"
                f"Genres: {', '.join(a.get('genres', [])[:3])}\nDesc: {(a.get('description') or '')[:150]}"
                for a in anime_list
            ]
        else:
            context = await build_context(english_q)
        answer = await ask_groq_async(question, context, history, user_language)

    # ── Manga ──
    elif any(kw in english_q.lower() for kw in ["manga", "manhwa", "manhua", "comic"]):
        context   = await build_context(english_q, "manga")
        answer    = await ask_groq_async(question, context, history, user_language)
        image_url = await fetch_anime_image(english_q)

    # ── Casual ──
    elif is_casual(english_q):
        answer = await casual_response_async(question, history, user_language)

    # ── General anime ──
    else:
        context   = await build_context(english_q, "anime")
        answer    = await ask_groq_async(question, context, history, user_language)
        image_url = await fetch_anime_image(english_q)

    # ── Log ──
    now = datetime.datetime.now()
    chat_logs.append({
        "time":    now.strftime("%H:%M"),
        "date":    now.strftime("%Y-%m-%d"),
        "hour":    now.hour,
        "session": session_id[:8],
        "message": question[:80],
        "answer":  answer[:80],
        "lang":    user_language,
    })
    bot_stats["total_messages"] = bot_stats.get("total_messages", 0) + 1
    active_users[session_id] = now.strftime("%H:%M")

    history.append({"role": "user",      "content": question})
    history.append({"role": "assistant", "content": answer})
    if len(history) > 20:
        chat_histories[session_id] = history[-20:]

    return JSONResponse({
        "answer": answer,
        "image_url": image_url,
        "chart_data": chart_data,
        "schedule_data": schedule_data
    })


# ═════════════════════════════════════════════════════════════════════════════
# Routes — Stats
# ═════════════════════════════════════════════════════════════════════════════
@app.get("/stats")
async def stats():
    return JSONResponse({
        "total_entries": "AniList Live",
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "genres": "50+"
    })


# ═════════════════════════════════════════════════════════════════════════════
# Routes — Auth
# ═════════════════════════════════════════════════════════════════════════════
@app.get("/auth/login")
async def auth_login():
    state = secrets.token_hex(16)
    resp  = RedirectResponse(url=get_oauth_url(state))
    resp.set_cookie("oauth_state", state, max_age=300, httponly=True)
    return resp

@app.get("/auth/callback")
async def auth_callback(request: Request, code: str = None):
    if not code:
        return RedirectResponse(url="/?error=no_code")

    token_data = await exchange_code(code)
    if "error" in token_data or "access_token" not in token_data:
        log.warning("OAuth failed: %s", token_data)
        return RedirectResponse(url="/?error=oauth_failed")

    access_token = token_data["access_token"]

    user = await get_discord_user(access_token)
    if not user or "id" not in user:
        return RedirectResponse(url="/?error=user_fetch_failed")

    guilds = await get_discord_guilds(access_token)

    session_token = secrets.token_hex(32)

    # FIX: Store access_token in memory only — it is NEVER written to disk.
    # The _save_sessions_to_disk() function strips it before writing.
    sessions[session_token] = {
        "id":           user.get("id"),
        "username":     user.get("username"),
        "avatar":       user.get("avatar"),
        "guilds":       guilds if isinstance(guilds, list) else [],
        "access_token": access_token,   # in-memory only
        "is_admin":     str(user.get("id")) in ADMIN_IDS,
        "_ts":          time.time(),
    }

    # Persist immediately (without access_token)
    _save_sessions_to_disk()

    resp = RedirectResponse(url="/dashboard")
    resp.set_cookie("kami_session", session_token, max_age=86400, httponly=True, samesite="lax")
    return resp

@app.get("/auth/logout")
async def auth_logout(request: Request):
    token = request.cookies.get("kami_session")
    if token and token in sessions:
        del sessions[token]
        _save_sessions_to_disk()
    resp = RedirectResponse(url="/")
    resp.delete_cookie("kami_session")
    return resp

@app.get("/auth/me")
async def auth_me(request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"logged_in": False})
    return JSONResponse({
        "logged_in": True,
        "id":        user["id"],
        "username":  user["username"],
        "avatar":    f"https://cdn.discordapp.com/avatars/{user['id']}/{user['avatar']}.png" if user.get("avatar") else None,
        "is_admin":  user["is_admin"],
    })


# ═════════════════════════════════════════════════════════════════════════════
# Routes — Guild / Config API
# ═════════════════════════════════════════════════════════════════════════════
@app.get("/api/guilds")
async def get_guilds(request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    guilds = user.get("guilds", [])

    bot_ids: set = set()
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(
                f"{DISCORD_API}/users/@me/guilds",
                headers={"Authorization": f"Bot {DISCORD_TOKEN}"}
            )
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list):
                    bot_ids = {g["id"] for g in data if isinstance(g, dict)}
            else:
                log.warning("Bot guild fetch failed: HTTP %s", r.status_code)
    except Exception as e:
        log.error("Bot guild fetch error: %s", e)

    result = []
    for g in guilds:
        try:
            is_admin_guild = (int(g.get("permissions", 0)) & 0x8) == 0x8
        except Exception:
            is_admin_guild = False
        bot_here = g.get("id") in bot_ids
        if is_admin_guild or bot_here:
            g["bot_in_server"] = bot_here
            g["user_is_admin"] = is_admin_guild
            result.append(g)
    return JSONResponse(result)

@app.get("/api/config/{guild_id}")
async def get_config(guild_id: str, request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    config = server_configs.get(guild_id, {
        "chat_channel": "kami-ai",
        "welcome_msg":  "⛩️ Welcome {user}! I'm KamiAI — your anime buddy!",
        "language":     "English",
        "banned":       False,
        "commands":     {"anime": True, "manga": True, "recommend": True, "top": True, "schedule": True, "ask": True},
    })
    return JSONResponse(config)

@app.post("/api/config/{guild_id}")
async def save_config(guild_id: str, request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    data = await request.json()
    server_configs[guild_id] = data
    save_json_file(CONFIGS_FILE, server_configs)
    return JSONResponse({"success": True})

@app.get("/api/xp/{guild_id}")
async def get_xp_leaderboard(guild_id: str, request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    xp_file = os.path.join(DATA_DIR, "xp_data.json")
    data = load_json_file(xp_file, {})
    guild_data = data.get(guild_id, {})
    sorted_users = sorted(guild_data.items(), key=lambda x: x[1].get("xp", 0), reverse=True)[:20]
    return JSONResponse({"leaderboard": [
        {"user_id": uid, "xp": info.get("xp", 0), "level": info.get("level", 0)}
        for uid, info in sorted_users
    ]})

@app.delete("/api/xp/{guild_id}/{user_id}")
async def reset_user_xp(guild_id: str, user_id: str, request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    xp_file = os.path.join(DATA_DIR, "xp_data.json")
    data = load_json_file(xp_file, {})
    if guild_id in data and user_id in data[guild_id]:
        del data[guild_id][user_id]
        save_json_file(xp_file, data)
    return JSONResponse({"success": True})

@app.get("/api/warnings/{guild_id}")
async def get_warnings(guild_id: str, request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    # FIX: serve from in-memory cache instead of disk read
    return JSONResponse({"warnings": _warnings_cache.get(guild_id, {})})

@app.delete("/api/warnings/{guild_id}/{user_id}")
async def clear_warnings(guild_id: str, user_id: str, request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    if guild_id in _warnings_cache and user_id in _warnings_cache[guild_id]:
        _warnings_cache[guild_id][user_id] = []
        save_json_file(WARNINGS_FILE, _warnings_cache)
    return JSONResponse({"success": True})

@app.get("/api/tickets/{guild_id}")
async def get_guild_tickets(guild_id: str, request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    # FIX: serve from in-memory cache instead of disk read
    return JSONResponse({"tickets": _tickets_cache.get(guild_id, {})})

@app.get("/api/rr/{guild_id}")
async def get_reaction_roles(guild_id: str, request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    rr_file = os.path.join(DATA_DIR, "reaction_roles.json")
    data = load_json_file(rr_file, {})
    return JSONResponse({"reaction_roles": data.get(guild_id, {})})

@app.post("/api/config/{guild_id}/module/{module_key}")
async def toggle_module_endpoint(guild_id: str, module_key: str, request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    data = await request.json()
    if guild_id not in server_configs:
        server_configs[guild_id] = {}
    if "modules" not in server_configs[guild_id]:
        server_configs[guild_id]["modules"] = {}
    if module_key not in server_configs[guild_id]["modules"]:
        server_configs[guild_id]["modules"][module_key] = {}
    server_configs[guild_id]["modules"][module_key]["enabled"] = data.get("enabled", False)
    save_json_file(CONFIGS_FILE, server_configs)
    return JSONResponse({"success": True})


# ═════════════════════════════════════════════════════════════════════════════
# Routes — Admin API
# ═════════════════════════════════════════════════════════════════════════════
@app.get("/api/admin/stats")
async def admin_stats(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return JSONResponse({
        "total_entries":     "AniList Live",
        "active_sessions":   len(sessions),
        "active_users":      len(active_users),
        "chat_logs_count":   len(chat_logs),
        "blacklisted_words": len(blacklisted.get("words", [])),
        "blacklisted_users": len(blacklisted.get("users", [])),
        "server_configs":    len(server_configs),
    })

@app.get("/api/admin/logs")
async def admin_logs(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return JSONResponse({"logs": list(reversed(chat_logs[-50:]))})

@app.get("/api/admin/blacklist")
async def get_blacklist(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return JSONResponse(blacklisted)

@app.post("/api/admin/blacklist/word")
async def add_blacklist_word(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    data = await request.json()
    word = data.get("word", "").strip().lower()[:100]
    if word and word not in blacklisted["words"]:
        blacklisted["words"].append(word)
        save_json_file(BLACKLIST_FILE, blacklisted)
    return JSONResponse({"success": True, "blacklist": blacklisted})

@app.delete("/api/admin/blacklist/word/{word}")
async def remove_blacklist_word(word: str, request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    if word in blacklisted["words"]:
        blacklisted["words"].remove(word)
        save_json_file(BLACKLIST_FILE, blacklisted)
    return JSONResponse({"success": True, "blacklist": blacklisted})

@app.post("/api/admin/blacklist/user")
async def add_blacklist_user(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    data = await request.json()
    uid  = data.get("user_id", "").strip()[:30]
    if uid and uid not in blacklisted["users"]:
        blacklisted["users"].append(uid)
        save_json_file(BLACKLIST_FILE, blacklisted)
    return JSONResponse({"success": True, "blacklist": blacklisted})

@app.delete("/api/admin/blacklist/user/{user_id}")
async def remove_blacklist_user(user_id: str, request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    if user_id in blacklisted["users"]:
        blacklisted["users"].remove(user_id)
        save_json_file(BLACKLIST_FILE, blacklisted)
    return JSONResponse({"success": True, "blacklist": blacklisted})

@app.post("/api/admin/refresh")
async def refresh_database(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    cache_clear()
    return JSONResponse({"success": True, "message": "Cache cleared! Fresh data will be fetched on next request ⛩️"})

@app.get("/api/admin/active-users")
async def get_active_users(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return JSONResponse({"active_users": active_users, "count": len(active_users)})

@app.get("/api/admin/bot-guilds")
async def get_bot_guilds(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(
                f"{DISCORD_API}/users/@me/guilds",
                headers={"Authorization": f"Bot {DISCORD_TOKEN}"}
            )
            if r.status_code == 200:
                guilds = r.json()
                if isinstance(guilds, list):
                    return JSONResponse({"guilds": guilds, "count": len(guilds)})
            else:
                log.warning("Bot guilds admin fetch: HTTP %s", r.status_code)
    except Exception as e:
        log.error("Bot guilds admin fetch error: %s", e)
        return JSONResponse({"guilds": [], "count": 0, "error": str(e)})
    return JSONResponse({"guilds": [], "count": 0})

@app.get("/api/maintenance/status")
async def maintenance_status():
    return JSONResponse(maintenance_mode)

@app.get("/api/admin/maintenance")
async def get_maintenance(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return JSONResponse(maintenance_mode)

@app.post("/api/admin/maintenance")
async def set_maintenance(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    data = await request.json()
    maintenance_mode["enabled"] = data.get("enabled", False)
    maintenance_mode["message"] = data.get("message", maintenance_mode["message"])[:300]
    save_json_file(MAINTENANCE_FILE, maintenance_mode)
    return JSONResponse({"success": True, "maintenance": maintenance_mode})

@app.get("/api/admin/bot-stats")
async def get_bot_stats(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    stop_words = {"the","a","an","is","in","of","to","what","who","how","are","i","me","my"}
    word_counts: dict[str, int] = defaultdict(int)
    for log_entry in chat_logs:
        for word in log_entry.get("message", "").lower().split():
            if word not in stop_words and len(word) > 2:
                word_counts[word] += 1
    top_words = sorted(word_counts.items(), key=lambda x: x[1], reverse=True)[:15]
    return JSONResponse({
        "total_messages":  bot_stats.get("total_messages", 0),
        "total_questions": len(chat_logs),
        "active_sessions": len(sessions),
        "uptime_since":    bot_stats.get("start_time", "-"),
        "top_words":       top_words,
        "servers_count":   len(server_configs),
    })

@app.get("/api/admin/announcements")
async def get_announcements(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return JSONResponse({"announcements": announcements})

@app.post("/api/admin/announcements")
async def add_announcement(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    data = await request.json()
    msg  = data.get("message", "").strip()[:500]
    if msg:
        announcements.insert(0, {
            "message": msg,
            "time":    datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "author":  user.get("username", "Admin"),
        })
        if len(announcements) > 20:
            announcements.pop()
        save_json_file(ANNOUNCEMENTS_FILE, announcements)
    return JSONResponse({"success": True, "announcements": announcements})

@app.delete("/api/admin/announcements/{idx}")
async def delete_announcement(idx: int, request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    if 0 <= idx < len(announcements):
        announcements.pop(idx)
        save_json_file(ANNOUNCEMENTS_FILE, announcements)
    return JSONResponse({"success": True, "announcements": announcements})

@app.get("/api/admin/vip")
async def get_vip(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return JSONResponse({"vip_users": vip_users})

@app.post("/api/admin/vip")
async def add_vip(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    data = await request.json()
    uid  = data.get("user_id", "").strip()[:30]
    note = data.get("note", "").strip()[:100]
    if uid and not any(v["id"] == uid for v in vip_users):
        vip_users.append({
            "id":    uid,
            "note":  note,
            "added": datetime.datetime.now().strftime("%Y-%m-%d")
        })
        save_json_file(VIP_FILE, vip_users)
    return JSONResponse({"success": True, "vip_users": vip_users})

@app.delete("/api/admin/vip/{user_id}")
async def remove_vip(user_id: str, request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    to_remove = [v for v in vip_users if v["id"] == user_id]
    for v in to_remove:
        vip_users.remove(v)
    save_json_file(VIP_FILE, vip_users)
    return JSONResponse({"success": True, "vip_users": vip_users})

@app.get("/api/admin/usage-graphs")
async def usage_graphs(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    hour_counts: list[int] = [0] * 24
    for entry in chat_logs:
        h = entry.get("hour")
        if h is not None:
            hour_counts[h] += 1
    day_counts: dict[str, int] = defaultdict(int)
    for entry in chat_logs:
        d = entry.get("date", "")
        if d:
            day_counts[d] += 1
    sorted_days = sorted(day_counts.items())[-7:]
    lang_counts: dict[str, int] = defaultdict(int)
    for entry in chat_logs:
        lang_counts[entry.get("lang", "English")] += 1
    stop_words = {"the", "a", "an", "is", "in", "of", "to", "what", "who", "how", "are", "i", "me", "my"}
    word_counts: dict[str, int] = defaultdict(int)
    for entry in chat_logs:
        for word in entry.get("message", "").lower().split():
            if word not in stop_words and len(word) > 2:
                word_counts[word] += 1
    top_words = sorted(word_counts.items(), key=lambda x: x[1], reverse=True)[:15]
    return JSONResponse({
        "hourly":    {"labels": [f"{h:02d}:00" for h in range(24)], "data": hour_counts},
        "daily":     {"labels": [d[0] for d in sorted_days], "data": [d[1] for d in sorted_days]},
        "languages": {"labels": list(lang_counts.keys()), "data": list(lang_counts.values())},
        "top_words": top_words,
        "total":     len(chat_logs),
    })

@app.post("/api/admin/broadcast")
async def broadcast_message(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    data = await request.json()
    msg  = data.get("message", "").strip()[:1000]
    if not msg:
        return JSONResponse({"error": "Empty message"}, status_code=400)
    # FIX: strip @everyone / @here so a compromised admin account can't mass-ping
    msg = sanitize_broadcast(msg)
    broadcast = {
        "message": msg,
        "time":    datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "author":  user.get("username", "Admin"),
        "sent":    False,
    }
    save_json_file(BROADCAST_FILE, broadcast)
    return JSONResponse({"success": True, "broadcast": broadcast})

@app.get("/api/admin/broadcast")
async def get_broadcast(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return JSONResponse(load_json_file(BROADCAST_FILE, {}))

@app.post("/api/admin/ban-server")
async def ban_server(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    data     = await request.json()
    guild_id = data.get("guild_id", "").strip()
    banned   = data.get("banned", True)
    reason   = data.get("reason", "Banned by admin")[:200]
    if not guild_id:
        return JSONResponse({"error": "No guild_id"}, status_code=400)
    if guild_id not in server_configs:
        server_configs[guild_id] = {}
    server_configs[guild_id]["banned"]     = banned
    server_configs[guild_id]["ban_reason"] = reason if banned else ""
    save_json_file(CONFIGS_FILE, server_configs)
    return JSONResponse({"success": True, "guild_id": guild_id, "banned": banned})

@app.get("/api/admin/server-configs")
async def get_all_server_configs(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    return JSONResponse({"configs": server_configs, "count": len(server_configs)})


# ═════════════════════════════════════════════════════════════════════════════
# Routes — Live Data APIs
# ═════════════════════════════════════════════════════════════════════════════
@app.get("/api/trending")
async def api_trending():
    result = await get_trending_anime(10)
    return JSONResponse({"trending": result})

@app.get("/api/season")
async def api_season():
    season, year, anime = await get_current_season()
    return JSONResponse({"season": season, "year": year, "anime": anime})

@app.get("/api/news")
async def api_news():
    news = await get_anime_news(6)
    return JSONResponse({"news": news})

@app.get("/api/chapters")
async def api_chapters():
    chapters = await get_latest_chapters(8)
    return JSONResponse({"chapters": chapters})

@app.get("/api/crunchyroll-new")
async def api_crunchyroll():
    episodes = await get_crunchyroll_episodes(8)
    return JSONResponse({"episodes": episodes})

@app.get("/api/watchlist/{user_id}")
async def api_watchlist(user_id: str, request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    if user.get("id") != user_id and not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    wl = load_json_file(WATCHLIST_FILE, {})
    return JSONResponse({"watchlist": wl.get(user_id, [])})


# ═════════════════════════════════════════════════════════════════════════════
# Routes — Support
# ═════════════════════════════════════════════════════════════════════════════
@app.post("/api/support")
async def submit_support(request: Request):
    client_ip = _get_client_ip(request)
    now = time.time()
    if client_ip in support_cooldowns and now - support_cooldowns[client_ip] < 300:
        wait = int(300 - (now - support_cooldowns[client_ip]))
        return JSONResponse({"error": f"Please wait {wait}s before sending another ticket."}, status_code=429)

    data    = await request.json()
    name    = data.get("name", "").strip()[:60]
    email   = data.get("email", "").strip()[:100]
    subject = data.get("subject", "").strip()[:100]
    message = data.get("message", "").strip()[:1000]

    if not name or not message or not subject:
        return JSONResponse({"error": "Name, subject and message are required."}, status_code=400)

    tickets = load_json_file(SUPPORT_FILE, [])
    ticket  = {
        "id":      len(tickets) + 1,
        "name":    name,
        "email":   email,
        "subject": subject,
        "message": message,
        "date":    datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "status":  "open",
    }
    tickets.insert(0, ticket)
    if len(tickets) > 200:
        tickets.pop()
    save_json_file(SUPPORT_FILE, tickets)

    if OWNER_DISCORD_ID:
        try:
            dm_text = (
                f"📩 **New Support Ticket #{ticket['id']}**\n"
                f"**From:** {name}" + (f" ({email})" if email else "") +
                f"\n**Subject:** {subject}\n**Message:**\n{message}\n**Date:** {ticket['date']}"
            )
            async with httpx.AsyncClient(timeout=8) as c:
                dm_resp = await c.post(
                    f"{DISCORD_API}/users/@me/channels",
                    headers={"Authorization": f"Bot {DISCORD_TOKEN}", "Content-Type": "application/json"},
                    json={"recipient_id": OWNER_DISCORD_ID},
                )
                if dm_resp.status_code == 200:
                    channel_id = dm_resp.json().get("id")
                    await c.post(
                        f"{DISCORD_API}/channels/{channel_id}/messages",
                        headers={"Authorization": f"Bot {DISCORD_TOKEN}", "Content-Type": "application/json"},
                        json={"content": dm_text},
                    )
        except Exception as e:
            log.error("Discord DM error: %s", e)

    support_cooldowns[client_ip] = now
    return JSONResponse({"success": True, "ticket_id": ticket["id"]})

@app.get("/api/admin/support")
async def get_support_tickets(request: Request):
    user = get_session(request)
    if not is_admin(user):
        return JSONResponse({"error": "Unauthorized"}, status_code=403)
    return JSONResponse({"tickets": load_json_file(SUPPORT_FILE, [])})

@app.post("/api/admin/support/{ticket_id}/close")
async def close_support_ticket(ticket_id: int, request: Request):
    user = get_session(request)
    if not is_admin(user):
        return JSONResponse({"error": "Unauthorized"}, status_code=403)
    tickets = load_json_file(SUPPORT_FILE, [])
    for t in tickets:
        if t.get("id") == ticket_id:
            t["status"] = "closed"
            break
    save_json_file(SUPPORT_FILE, tickets)
    return JSONResponse({"success": True})


# ═════════════════════════════════════════════════════════════════════════════
# PWA
# ═════════════════════════════════════════════════════════════════════════════
@app.get("/manifest.json")
async def manifest():
    return JSONResponse({
        "name":             "KamiAI — God of Anime",
        "short_name":       "KamiAI",
        "description":      "Your ultimate anime & manga AI companion",
        "start_url":        "/",
        "display":          "standalone",
        "background_color": "#0a0a0f",
        "theme_color":      "#ff6b35",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
        "categories": ["entertainment", "education"],
    })

@app.get("/sw.js")
async def service_worker():
    sw_code = """
const CACHE_NAME = 'kamai-v2';
const STATIC_ASSETS = ['/', '/manifest.json'];
self.addEventListener('install', e => { e.waitUntil(caches.open(CACHE_NAME).then(c => c.addAll(STATIC_ASSETS))); self.skipWaiting(); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k))))); self.clients.claim(); });
self.addEventListener('fetch', e => {
    if (e.request.method !== 'GET') return;
    if (e.request.url.includes('/chat') || e.request.url.includes('/api/')) return;
    e.respondWith(fetch(e.request).then(res => { caches.open(CACHE_NAME).then(c => c.put(e.request, res.clone())); return res; }).catch(() => caches.match(e.request)));
});
"""
    return Response(content=sw_code, media_type="application/javascript")

@app.get("/offline", response_class=HTMLResponse)
async def offline_page():
    return """<!DOCTYPE html><html><head><meta charset="UTF-8"><title>KamiAI — Offline</title>
<style>*{margin:0;padding:0;box-sizing:border-box}body{background:#0a0a0f;color:#eee;font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;text-align:center;padding:20px}.icon{font-size:4rem;margin-bottom:20px}h1{font-size:1.5rem;color:#ff6b35;margin-bottom:10px}p{color:#666;margin-bottom:24px}button{background:linear-gradient(135deg,#ff6b35,#ff2d55);border:none;color:#fff;padding:12px 28px;border-radius:25px;font-size:1rem;cursor:pointer}</style>
</head><body><div><div class="icon">⛩️</div><h1>You're Offline, Nakama!</h1><p>KamiAI needs an internet connection.</p><button onclick="location.reload()">🔄 Try Again</button></div></body></html>"""

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)