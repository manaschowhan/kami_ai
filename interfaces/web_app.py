import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import *

import json
import requests
import datetime
import secrets
import time
import re
from collections import Counter, defaultdict
from groq import Groq
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

# ─────────────────────────────────────
# API-only mode — no local database
# ─────────────────────────────────────
print("⛩️  KamiAI Web — API-only mode (AniList + Jikan + Groq)")

client = Groq(api_key=GROQ_API_KEY)
app    = FastAPI()

# ─────────────────────────────────────
# CORS
# ─────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)

# ─────────────────────────────────────
# Web Rate Limiter
# ─────────────────────────────────────
web_rate_limits = defaultdict(list)
WEB_RATE_MAX    = 10
WEB_RATE_WINDOW = 30

def is_web_rate_limited(ip: str) -> bool:
    now = time.time()
    web_rate_limits[ip] = [t for t in web_rate_limits[ip] if now - t < WEB_RATE_WINDOW]
    if len(web_rate_limits[ip]) >= WEB_RATE_MAX:
        return True
    web_rate_limits[ip].append(now)
    return False

# ─────────────────────────────────────
# File paths
# ─────────────────────────────────────
DATA_DIR           = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
CONFIGS_FILE       = os.path.join(DATA_DIR, "server_configs.json")
BLACKLIST_FILE     = os.path.join(DATA_DIR, "blacklist.json")
ANNOUNCEMENTS_FILE = os.path.join(DATA_DIR, "announcements.json")
VIP_FILE           = os.path.join(DATA_DIR, "vip_users.json")
MAINTENANCE_FILE   = os.path.join(DATA_DIR, "maintenance.json")
SUPPORT_FILE       = os.path.join(DATA_DIR, "support_tickets.json")
BROADCAST_FILE     = os.path.join(DATA_DIR, "broadcast.json")
WATCHLIST_FILE     = os.path.join(DATA_DIR, "watchlists.json")

os.makedirs(DATA_DIR, exist_ok=True)

def load_json_file(path, default):
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        print(f"⚠️  Failed to load {path}: {e}")
    return default

def save_json_file(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print(f"⚠️  Failed to save {path}: {e}")
        return False

# ─────────────────────────────────────
# In-memory state
# ─────────────────────────────────────
chat_histories = {}
sessions       = {}
chat_logs      = []
active_users   = {}

server_configs   = load_json_file(CONFIGS_FILE,       {})
blacklisted      = load_json_file(BLACKLIST_FILE,     {"words": [], "users": []})
announcements    = load_json_file(ANNOUNCEMENTS_FILE, [])
vip_users        = load_json_file(VIP_FILE,           [])
maintenance_mode = load_json_file(MAINTENANCE_FILE,   {"enabled": False, "message": "KamiAI is under maintenance. Back soon! ⛩️"})
bot_stats        = {"total_messages": 0, "start_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}

print(f"💾 Loaded {len(server_configs)} server configs")
print(f"🚫 Loaded {len(blacklisted.get('words',[]))} blacklisted words")

# ─────────────────────────────────────
# Discord OAuth
# ─────────────────────────────────────
DISCORD_API  = "https://discord.com/api/v10"
OWNER_DISCORD_ID = "512668672297533451"

def get_oauth_url(state):
    from urllib.parse import quote
    return (f"https://discord.com/api/oauth2/authorize"
            f"?client_id={DISCORD_CLIENT_ID}"
            f"&redirect_uri={quote(DISCORD_REDIRECT_URI, safe='')}"
            f"&response_type=code"
            f"&scope=identify%20guilds"
            f"&state={state}")

def exchange_code(code):
    r = requests.post(f"{DISCORD_API}/oauth2/token",
        data={"client_id": DISCORD_CLIENT_ID, "client_secret": DISCORD_CLIENT_SECRET,
              "grant_type": "authorization_code", "code": code, "redirect_uri": DISCORD_REDIRECT_URI},
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    return r.json()

def get_discord_user(access_token):
    r = requests.get(f"{DISCORD_API}/users/@me", headers={"Authorization": f"Bearer {access_token}"})
    return r.json()

def get_discord_guilds(access_token):
    r = requests.get(f"{DISCORD_API}/users/@me/guilds", headers={"Authorization": f"Bearer {access_token}"})
    return r.json()

def get_session(request: Request):
    token = request.cookies.get("kami_session")
    if token and token in sessions:
        return sessions[token]
    return None

def is_admin(user):
    return user and str(user.get("id")) in ADMIN_IDS

# ─────────────────────────────────────
# AniList helpers
# ─────────────────────────────────────
def anilist_query(query, variables={}):
    try:
        r = requests.post(
            "https://graphql.anilist.co",
            json={"query": query, "variables": variables},
            headers={"Content-Type": "application/json"},
            timeout=10
        )
        if r.status_code == 200:
            return r.json().get("data", {})
    except Exception as e:
        print(f"AniList error: {e}")
    return {}

def search_anime_anilist(query, limit=5):
    data = anilist_query("""
    query($search: String, $limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(search: $search, type: ANIME, isAdult: false, sort: SEARCH_MATCH) {
                id title { english romaji }
                averageScore episodes status genres
                description(asHtml: false)
                coverImage { medium } siteUrl
            }
        }
    }
    """, {"search": query, "limit": limit})
    return data.get("Page", {}).get("media", [])

def search_manga_anilist(query, limit=5):
    data = anilist_query("""
    query($search: String, $limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(search: $search, type: MANGA, isAdult: false, sort: SEARCH_MATCH) {
                id title { english romaji }
                averageScore chapters volumes status genres
                description(asHtml: false)
                coverImage { medium } siteUrl
            }
        }
    }
    """, {"search": query, "limit": limit})
    return data.get("Page", {}).get("media", [])

def get_top_anime_anilist(limit=15):
    data = anilist_query("""
    query($limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(sort: SCORE_DESC, type: ANIME, isAdult: false, format_in: [TV, MOVIE]) {
                id title { english romaji }
                averageScore episodes genres format siteUrl
            }
        }
    }
    """, {"limit": limit})
    return data.get("Page", {}).get("media", [])

def get_genre_anime_anilist(genre, limit=10):
    data = anilist_query("""
    query($genre: String, $limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(genre: $genre, sort: SCORE_DESC, type: ANIME, isAdult: false, format_in: [TV]) {
                id title { english romaji }
                averageScore episodes genres siteUrl
                description(asHtml: false)
            }
        }
    }
    """, {"genre": genre, "limit": limit})
    return data.get("Page", {}).get("media", [])

def build_context_anilist(query, media_type="anime"):
    if media_type == "manga":
        results = search_manga_anilist(query, 5)
    else:
        results = search_anime_anilist(query, 5)

    if not results:
        # Fallback to Jikan
        return live_jikan_search(query)

    context = []
    for m in results:
        title  = m.get("title", {}).get("english") or m.get("title", {}).get("romaji", "?")
        score  = round(m["averageScore"] / 10, 1) if m.get("averageScore") else "N/A"
        genres = ", ".join(m.get("genres", [])[:4])
        desc   = (m.get("description") or "")[:250].replace("<br>", "").replace("<i>", "").replace("</i>", "")
        eps    = m.get("episodes") or m.get("chapters", "?")
        status = m.get("status", "?")
        context.append(f"Title: {title}\nScore: {score}/10\nEpisodes/Chapters: {eps}\nStatus: {status}\nGenres: {genres}\nDescription: {desc}")

    # Add Google for recent queries
    recent_kw = ["latest", "recent", "new", "2024", "2025", "2026", "announced", "upcoming"]
    if any(kw in query.lower() for kw in recent_kw):
        google = google_search(f"anime {query}", 3)
        context += [f"Source: {r['title']}\nInfo: {r['snippet']}" for r in google]

    return context

# ─────────────────────────────────────
# Jikan helpers
# ─────────────────────────────────────
def live_jikan_search(query, limit=5):
    try:
        r = requests.get(
            f"https://api.jikan.moe/v4/anime?q={requests.utils.quote(query)}&limit={limit}&order_by=score&sort=desc",
            timeout=8
        )
        if r.status_code == 200:
            results = []
            for anime in r.json().get("data", []):
                if anime.get("rating") == "Rx - Hentai":
                    continue
                results.append(f"Title: {anime.get('title')}\nScore: {anime.get('score')}\nEpisodes: {anime.get('episodes')}\nStatus: {anime.get('status')}\nSynopsis: {(anime.get('synopsis') or '')[:300]}")
            return results
    except Exception as e:
        print(f"Jikan error: {e}")
    return []

def fetch_anime_image(title):
    try:
        r = requests.get(f"https://api.jikan.moe/v4/anime?q={requests.utils.quote(title)}&limit=1", timeout=5)
        if r.status_code == 200:
            data = r.json().get("data", [])
            if data:
                return data[0].get("images", {}).get("jpg", {}).get("large_image_url")
    except:
        pass
    return None

# ─────────────────────────────────────
# Google Search
# ─────────────────────────────────────
def google_search(query, num_results=5):
    try:
        r = requests.get(
            "https://www.googleapis.com/customsearch/v1",
            params={"key": GOOGLE_API_KEY, "cx": GOOGLE_CX, "q": query, "num": num_results},
            timeout=8
        )
        if r.status_code == 200:
            return [{"title": i.get("title", ""), "snippet": i.get("snippet", ""), "link": i.get("link", "")}
                    for i in r.json().get("items", [])]
    except:
        pass
    return []

# ─────────────────────────────────────
# Schedule
# ─────────────────────────────────────
def get_todays_schedule():
    try:
        now      = datetime.datetime.now()
        start_ts = int(datetime.datetime(now.year, now.month, now.day, 0, 0, 0).timestamp())
        end_ts   = int(datetime.datetime(now.year, now.month, now.day, 23, 59, 59).timestamp())
        today    = now.strftime("%A")
        data = anilist_query("""
        query($start: Int, $end: Int) {
            Page(page: 1, perPage: 30) {
                airingSchedules(airingAt_greater: $start, airingAt_lesser: $end, sort: TIME) {
                    airingAt episode
                    media {
                        title { english romaji }
                        averageScore genres format
                        coverImage { medium } siteUrl isAdult
                    }
                }
            }
        }
        """, {"start": start_ts, "end": end_ts})
        schedules = data.get("Page", {}).get("airingSchedules", [])
        schedule  = []
        for item in schedules:
            media = item.get("media", {})
            if media.get("isAdult", False):
                continue
            title = media.get("title", {}).get("english") or media.get("title", {}).get("romaji") or "Unknown"
            score = media.get("averageScore")
            schedule.append({
                "title":       title,
                "episode":     item.get("episode", "?"),
                "rating":      round(score / 10, 1) if score else "N/A",
                "genres":      media.get("genres", [])[:3],
                "image":       media.get("coverImage", {}).get("medium"),
                "type":        media.get("format", "TV"),
                "airing_time": datetime.datetime.fromtimestamp(item.get("airingAt", 0)).strftime("%H:%M"),
                "url":         media.get("siteUrl", "https://anilist.co")
            })
        return today, schedule
    except Exception as e:
        print(f"Schedule error: {e}")
    return None, []

# ─────────────────────────────────────
# Language & AI helpers
# ─────────────────────────────────────
def detect_and_translate(text):
    try:
        response = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": 'Detect language. Supports: English, Hindi, Bengali, Japanese only. Others = English. Return ONLY JSON: {"language":"Hindi","english":"translated","is_english":false}'},
                {"role": "user", "content": text}
            ],
            max_tokens=200
        )
        result   = json.loads(response.choices[0].message.content.strip())
        language = result.get("language", "English")
        if language not in ["English", "Hindi", "Bengali", "Japanese"]:
            language = "English"
        return language, result.get("english", text), language == "English"
    except:
        return "English", text, True

def lang_note_for(user_language):
    if user_language == "Hindi":
        return "\nReply in casual Hinglish — use 'yaar', 'bhai', 'arre'. Mix Hindi and English naturally. NOT formal Hindi."
    elif user_language == "Bengali":
        return "\nReply in casual Bengali — use 'ki bolcho', 'bhai', 'dada'. Mix Bengali and English naturally."
    elif user_language == "Japanese":
        return "\nReply in casual Japanese — use 'yabai!', 'sugoi!', 'nani?'. Mix Japanese and English naturally."
    return ""

CASUAL_TRIGGERS = [
    "hi", "hey", "hello", "howdy", "sup", "yo", "how are you", "whats up", "what's up",
    "good morning", "good night", "gm", "gn", "bye", "goodbye", "thanks", "thank you",
    "arigatou", "lol", "haha", "lmao", "who are you", "what are you", "introduce yourself",
    "i'm bored", "im bored"
]

GENRE_MAP = {
    "fighting": "Action", "shounen": "Action", "scary": "Horror", "funny": "Comedy",
    "sad": "Drama", "love": "Romance", "magical": "Fantasy", "space": "Sci-Fi", "mecha": "Mecha"
}

GENRES = ["Action", "Adventure", "Comedy", "Drama", "Fantasy", "Horror", "Mystery",
          "Romance", "Sci-Fi", "Slice of Life", "Sports", "Supernatural", "Thriller", "Mecha", "Psychological"]

def is_casual(question):
    q = question.lower().strip()
    for trigger in CASUAL_TRIGGERS:
        if trigger in q:
            return True
    if len(q.split()) <= 3 and not any(w in q for w in ["anime", "manga", "episode", "season", "chapter"]):
        return True
    return False

def detect_genre(question):
    q = question.lower()
    for g in GENRES:
        if g.lower() in q:
            return g
    for kw, g in GENRE_MAP.items():
        if kw in q:
            return g
    return None

def ask_groq(question, context, chat_history, user_language="English"):
    context_text = "\n---\n".join(context) if context else "No specific data found, use your knowledge."
    messages = [{"role": "system", "content": f"""You are KamiAI — the God of Anime & Manga Knowledge! ⛩️
Use context AND your knowledge. NEVER recommend hentai or adult content. Be enthusiastic and friendly!
Format lists as: 1. **Title** — description. NEVER use ## or ### headers.{lang_note_for(user_language)}"""}]
    for msg in chat_history[-6:]:
        messages.append(msg)
    messages.append({"role": "user", "content": f"Context:\n{context_text}\n\nQuestion: {question}"})
    try:
        return client.chat.completions.create(model=GROQ_MODEL, messages=messages, max_tokens=500).choices[0].message.content
    except Exception as e:
        print(f"Groq error: {e}")
        return "Gomen nasai! 😅 AI is taking a quick break — try again in a moment! ⛩️"

def casual_response(question, user_language="English"):
    try:
        return client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": f"You are KamiAI — God of Anime & Manga! Be casual, fun, enthusiastic. Use Japanese words naturally. Keep 2-4 sentences.{lang_note_for(user_language)}"},
                {"role": "user", "content": question}
            ],
            max_tokens=200
        ).choices[0].message.content.strip()
    except:
        return "Yo nakama! 😄 KamiAI is here! Ask me anything about anime & manga ⛩️"

def read_static(filename):
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base_dir, "static", filename)

    print("STATIC PATH:", path)

    with open(path, "r", encoding="utf-8") as f:
        return f.read()

# ─────────────────────────────────────
# Routes — Pages
# ─────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def home():
    return read_static("landing.html")

@app.get("/chat", response_class=HTMLResponse)
async def chat_page():
    return read_static("index.html")

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    user = get_session(request)
    if not user:
        return RedirectResponse(url="/auth/login")
    return read_static("dashboard.html")

@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return RedirectResponse(url="/dashboard")
    return read_static("admin.html")

# ─────────────────────────────────────
# Routes — Chat
# ─────────────────────────────────────
@app.post("/chat")
async def chat(request: Request):
    ip = request.client.host if request.client else "unknown"
    if is_web_rate_limited(ip):
        return JSONResponse({"answer": "⏳ Slow down nakama! Too many requests. Try again in 30 seconds! ⛩️", "image_url": None, "chart_data": None, "schedule_data": None}, status_code=429)

    data       = await request.json()
    question   = data.get("message", "").strip()
    session_id = data.get("session_id", "default")

    if not question:
        return JSONResponse({"error": "Empty message"}, status_code=400)
    if len(question) > 500:
        return JSONResponse({"answer": "⚠️ Message too long! Keep it under 500 characters ⛩️", "image_url": None, "chart_data": None, "schedule_data": None}, status_code=400)
    if len(session_id) > 50:
        session_id = session_id[:50]

    if session_id not in chat_histories:
        chat_histories[session_id] = []
    chat_history = chat_histories[session_id]

    if maintenance_mode["enabled"]:
        return JSONResponse({"answer": f"🔧 {maintenance_mode['message']}", "image_url": None, "chart_data": None, "schedule_data": None})

    for word in blacklisted["words"]:
        if word.lower() in question.lower():
            return JSONResponse({"answer": "⚠️ Your message contains restricted content!", "image_url": None, "chart_data": None, "schedule_data": None})

    image_url = None
    chart_data = None
    schedule_data = None

    user_language, english_question, is_english = detect_and_translate(question)

    # ── Schedule detection ──
    schedule_keywords = ["airing today", "today's anime", "what's airing", "schedule", "airing now", "currently airing", "what anime today", "today schedule"]
    if any(kw in english_question.lower() for kw in schedule_keywords):
        day, schedule = get_todays_schedule()
        if schedule:
            schedule_data = {"day": day, "anime": schedule}
            answer = f"📅 Here's what's airing this {day}, nakama! {len(schedule)} anime today! ⛩️🔥"
        else:
            answer = "Gomen nasai! 😅 Schedule service temporarily unavailable. Try again soon! ⛩️"
        chat_history.append({"role": "user", "content": question})
        chat_history.append({"role": "assistant", "content": answer})
        return JSONResponse({"answer": answer, "image_url": None, "chart_data": None, "schedule_data": schedule_data})

    # ── Casual ──
    if is_casual(english_question):
        answer = casual_response(question, user_language)

    # ── Top rated ──
    elif any(kw in english_question.lower() for kw in ["top rated", "highest rated", "best anime ever", "top 10 anime"]):
        top_list = get_top_anime_anilist(15)
        context  = [f"Title: {(a.get('title',{}).get('english') or a.get('title',{}).get('romaji','?'))}\nScore: {round(a['averageScore']/10,1) if a.get('averageScore') else 'N/A'}/10\nGenres: {', '.join(a.get('genres',[])[:3])}" for a in top_list]
        answer   = ask_groq(question, context, chat_history, user_language)

    # ── Genre recommendation ──
    elif any(kw in english_question.lower() for kw in ["recommend", "suggestion", "what should i watch"]):
        genre = detect_genre(english_question)
        if genre:
            anime_list = get_genre_anime_anilist(genre, 10)
            context    = [f"Title: {(a.get('title',{}).get('english') or a.get('title',{}).get('romaji','?'))}\nScore: {round(a['averageScore']/10,1) if a.get('averageScore') else 'N/A'}/10\nGenres: {', '.join(a.get('genres',[])[:3])}\nDesc: {(a.get('description') or '')[:150]}" for a in anime_list]
        else:
            context = build_context_anilist(english_question)
        answer = ask_groq(question, context, chat_history, user_language)

    # ── Manga query ──
    elif any(kw in english_question.lower() for kw in ["manga", "manhwa", "manhua", "comic"]):
        context   = build_context_anilist(english_question, "manga")
        answer    = ask_groq(question, context, chat_history, user_language)
        image_url = fetch_anime_image(english_question)

    # ── Normal anime query ──
    else:
        context   = build_context_anilist(english_question, "anime")
        answer    = ask_groq(question, context, chat_history, user_language)
        image_url = fetch_anime_image(english_question)

    # ── Log ──
    now = datetime.datetime.now()
    chat_logs.append({
        "time":    now.strftime("%H:%M"),
        "date":    now.strftime("%Y-%m-%d"),
        "hour":    now.hour,
        "session": session_id[:8],
        "message": question[:80],
        "answer":  answer[:80],
        "lang":    user_language
    })
    if len(chat_logs) > 500:
        chat_logs.pop(0)
    bot_stats["total_messages"] += 1
    active_users[session_id] = datetime.datetime.now().strftime("%H:%M")

    chat_history.append({"role": "user", "content": question})
    chat_history.append({"role": "assistant", "content": answer})
    if len(chat_history) > 20:
        chat_histories[session_id] = chat_history[-20:]

    return JSONResponse({"answer": answer, "image_url": image_url, "chart_data": chart_data, "schedule_data": schedule_data})

# ─────────────────────────────────────
# Routes — Stats
# ─────────────────────────────────────
@app.get("/stats")
async def stats():
    return JSONResponse({
        "total_entries": "AniList Live",
        "app_name":      APP_NAME,
        "version":       APP_VERSION,
        "genres":        "50+"
    })

# ─────────────────────────────────────
# Routes — Discord OAuth
# ─────────────────────────────────────
@app.get("/auth/login")
async def auth_login():
    state = secrets.token_hex(16)
    resp  = RedirectResponse(url=get_oauth_url(state))
    resp.set_cookie("oauth_state", state, max_age=300)
    return resp

@app.get("/auth/callback")
async def auth_callback(request: Request, code: str = None):
    if not code:
        return RedirectResponse(url="/?error=no_code")
    token_data = exchange_code(code)
    if "access_token" not in token_data:
        return RedirectResponse(url="/?error=oauth_failed")
    access_token  = token_data["access_token"]
    user          = get_discord_user(access_token)
    guilds        = get_discord_guilds(access_token)
    session_token = secrets.token_hex(32)
    sessions[session_token] = {
        "id":           user.get("id"),
        "username":     user.get("username"),
        "avatar":       user.get("avatar"),
        "guilds":       guilds if isinstance(guilds, list) else [],
        "access_token": access_token,
        "is_admin":     str(user.get("id")) in ADMIN_IDS
    }
    resp = RedirectResponse(url="/dashboard")
    resp.set_cookie("kami_session", session_token, max_age=86400, httponly=True)
    return resp

@app.get("/auth/logout")
async def auth_logout(request: Request):
    token = request.cookies.get("kami_session")
    if token and token in sessions:
        del sessions[token]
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
        "is_admin":  user["is_admin"]
    })

# ─────────────────────────────────────
# Routes — Guild / Config API
# ─────────────────────────────────────
@app.get("/api/guilds")
async def get_guilds(request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    guilds = user.get("guilds", [])
    try:
        r        = requests.get(f"{DISCORD_API}/users/@me/guilds", headers={"Authorization": f"Bot {DISCORD_TOKEN}"}, timeout=8)
        bot_ids  = {g["id"] for g in r.json() if isinstance(g, dict)} if r.status_code == 200 else set()
    except:
        bot_ids = set()
    result = []
    for g in guilds:
        try:
            is_admin_guild = (int(g.get("permissions", 0)) & 0x8) == 0x8
        except:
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
        "welcome_msg":  "⛩️ Welcome {user} to the server! I'm KamiAI — your anime & manga buddy!",
        "language":     "English",
        "banned":       False,
        "commands":     {"anime": True, "manga": True, "recommend": True, "top": True, "schedule": True, "ask": True}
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

# ─────────────────────────────────────
# Routes — Admin API
# ─────────────────────────────────────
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
        "blacklisted_words": len(blacklisted["words"]),
        "blacklisted_users": len(blacklisted["users"]),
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
    word = data.get("word", "").strip().lower()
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
    uid  = data.get("user_id", "").strip()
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
    return JSONResponse({"success": True, "message": "Cache cleared! ⛩️"})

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
        r      = requests.get(f"{DISCORD_API}/users/@me/guilds", headers={"Authorization": f"Bot {DISCORD_TOKEN}"}, timeout=8)
        guilds = r.json()
        if isinstance(guilds, list):
            return JSONResponse({"guilds": guilds, "count": len(guilds)})
    except Exception as e:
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
    maintenance_mode["message"] = data.get("message", maintenance_mode["message"])
    save_json_file(MAINTENANCE_FILE, maintenance_mode)
    return JSONResponse({"success": True, "maintenance": maintenance_mode})

@app.get("/api/admin/bot-stats")
async def get_bot_stats(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    stop_words = {"the","a","an","is","in","of","to","what","who","how","are","was","were","i","me","my","do","does","can","please","help"}
    word_counts = defaultdict(int)
    for log in chat_logs:
        for word in log.get("message", "").lower().split():
            if word not in stop_words and len(word) > 2:
                word_counts[word] += 1
    top_words = sorted(word_counts.items(), key=lambda x: x[1], reverse=True)[:15]
    return JSONResponse({
        "total_messages":  bot_stats["total_messages"],
        "total_questions": len(chat_logs),
        "active_sessions": len(sessions),
        "uptime_since":    bot_stats["start_time"],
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
    msg  = data.get("message", "").strip()
    if msg:
        announcements.insert(0, {"message": msg, "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "author": user.get("username", "Admin")})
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
    uid  = data.get("user_id", "").strip()
    note = data.get("note", "").strip()
    if uid and not any(v["id"] == uid for v in vip_users):
        vip_users.append({"id": uid, "note": note, "added": datetime.datetime.now().strftime("%Y-%m-%d")})
        save_json_file(VIP_FILE, vip_users)
    return JSONResponse({"success": True, "vip_users": vip_users})

@app.delete("/api/admin/vip/{user_id}")
async def remove_vip(user_id: str, request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    global vip_users
    vip_users = [v for v in vip_users if v["id"] != user_id]
    save_json_file(VIP_FILE, vip_users)
    return JSONResponse({"success": True, "vip_users": vip_users})

@app.get("/api/admin/usage-graphs")
async def usage_graphs(request: Request):
    user = get_session(request)
    if not user or not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    hour_counts = [0] * 24
    for log in chat_logs:
        h = log.get("hour")
        if h is not None:
            hour_counts[h] += 1
    day_counts = defaultdict(int)
    for log in chat_logs:
        d = log.get("date", "")
        if d:
            day_counts[d] += 1
    sorted_days = sorted(day_counts.items())[-7:]
    lang_counts = defaultdict(int)
    for log in chat_logs:
        lang_counts[log.get("lang", "English")] += 1
    stop_words = {"the","a","an","is","in","of","to","what","who","how","are","i","me","my"}
    word_counts = defaultdict(int)
    for log in chat_logs:
        for word in log.get("message", "").lower().split():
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
    msg  = data.get("message", "").strip()
    if not msg:
        return JSONResponse({"error": "Empty message"}, status_code=400)
    broadcast = {"message": msg, "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "author": user.get("username", "Admin"), "sent": False}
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
    reason   = data.get("reason", "Banned by admin")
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

# ─────────────────────────────────────
# Routes — Live Data APIs
# ─────────────────────────────────────
@app.get("/api/trending")
async def get_trending():
    data = anilist_query("""
    query {
        Page(page:1, perPage:10) {
            media(sort:TRENDING_DESC, type:ANIME, isAdult:false) {
                id title { english romaji }
                averageScore genres coverImage { medium } siteUrl status episodes
            }
        }
    }
    """)
    return JSONResponse({"trending": data.get("Page", {}).get("media", [])})

@app.get("/api/season")
async def get_season():
    now   = datetime.datetime.now()
    month = now.month
    year  = now.year
    if month in [1,2,3]:   season = "WINTER"
    elif month in [4,5,6]: season = "SPRING"
    elif month in [7,8,9]: season = "SUMMER"
    else:                   season = "FALL"
    data = anilist_query("""
    query($season:MediaSeason,$year:Int) {
        Page(page:1,perPage:12) {
            media(season:$season,seasonYear:$year,type:ANIME,sort:POPULARITY_DESC,isAdult:false) {
                id title { english romaji }
                averageScore genres episodes status coverImage { medium } siteUrl
            }
        }
    }
    """, {"season": season, "year": year})
    return JSONResponse({"season": season, "year": year, "anime": data.get("Page", {}).get("media", [])})

@app.get("/api/news")
async def get_news():
    try:
        r = requests.get("https://api.jikan.moe/v4/news?type=anime&limit=6", timeout=8)
        if r.status_code == 200:
            return JSONResponse({"news": r.json().get("data", [])})
    except Exception as e:
        print(f"News error: {e}")
    return JSONResponse({"news": []})

@app.get("/api/chapters")
async def get_chapters():
    try:
        r = requests.get(
            "https://api.mangadex.org/chapter",
            params={"limit": 8, "order[publishAt]": "desc", "translatedLanguage[]": "en",
                    "contentRating[]": ["safe", "suggestive"], "includes[]": "manga"},
            timeout=8
        )
        if r.status_code == 200:
            chapters = []
            for ch in r.json().get("data", []):
                attrs       = ch.get("attributes", {})
                manga_title = "Unknown"
                for rel in ch.get("relationships", []):
                    if rel.get("type") == "manga":
                        titles      = rel.get("attributes", {}).get("title", {})
                        manga_title = titles.get("en") or (list(titles.values())[0] if titles else "Unknown")
                        break
                chapters.append({"manga": manga_title, "chapter": attrs.get("chapter", "?"), "title": attrs.get("title", ""), "url": f"https://mangadex.org/chapter/{ch['id']}"})
            return JSONResponse({"chapters": chapters})
    except Exception as e:
        print(f"Chapters error: {e}")
    return JSONResponse({"chapters": []})

@app.get("/api/crunchyroll-new")
async def get_crunchyroll():
    try:
        r = requests.get("https://www.crunchyroll.com/rss/anime", headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        if r.status_code == 200:
            items   = re.findall(r"<item>(.*?)</item>", r.text, re.DOTALL)
            results = []
            for item in items[:8]:
                title = re.search(r"<title><!\[CDATA\[(.*?)\]\]></title>", item)
                link  = re.search(r"<link>(.*?)</link>", item)
                date  = re.search(r"<pubDate>(.*?)</pubDate>", item)
                if title:
                    results.append({"title": title.group(1).strip(), "url": link.group(1).strip() if link else "https://crunchyroll.com", "date": date.group(1).strip()[:16] if date else ""})
            return JSONResponse({"episodes": results})
    except Exception as e:
        print(f"Crunchyroll error: {e}")
    return JSONResponse({"episodes": []})

@app.get("/api/watchlist/{user_id}")
async def get_watchlist(user_id: str, request: Request):
    user = get_session(request)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)
    if user.get("id") != user_id and not is_admin(user):
        return JSONResponse({"error": "Forbidden"}, status_code=403)
    wl = load_json_file(WATCHLIST_FILE, {})
    return JSONResponse({"watchlist": wl.get(user_id, [])})

# ─────────────────────────────────────
# Routes — Support
# ─────────────────────────────────────
support_cooldowns = {}

@app.post("/api/support")
async def submit_support(request: Request):
    ip  = request.client.host if request.client else "unknown"
    now = time.time()
    if ip in support_cooldowns and now - support_cooldowns[ip] < 300:
        wait = int(300 - (now - support_cooldowns[ip]))
        return JSONResponse({"error": f"Please wait {wait}s before sending another ticket."}, status_code=429)
    data    = await request.json()
    name    = data.get("name", "").strip()[:60]
    email   = data.get("email", "").strip()[:100]
    subject = data.get("subject", "").strip()[:100]
    message = data.get("message", "").strip()[:1000]
    if not name or not message or not subject:
        return JSONResponse({"error": "Name, subject and message are required."}, status_code=400)
    tickets = load_json_file(SUPPORT_FILE, [])
    ticket  = {"id": len(tickets) + 1, "name": name, "email": email, "subject": subject, "message": message, "date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "status": "open", "ip": ip}
    tickets.insert(0, ticket)
    if len(tickets) > 200:
        tickets.pop()
    save_json_file(SUPPORT_FILE, tickets)
    try:
        dm_text  = f"📩 **New Support Ticket #{ticket['id']}**\n**From:** {name}" + (f" ({email})" if email else "") + f"\n**Subject:** {subject}\n**Message:**\n{message}\n**Date:** {ticket['date']}"
        dm_resp  = requests.post(f"{DISCORD_API}/users/@me/channels", headers={"Authorization": f"Bot {DISCORD_TOKEN}", "Content-Type": "application/json"}, json={"recipient_id": OWNER_DISCORD_ID}, timeout=8)
        if dm_resp.status_code == 200:
            channel_id = dm_resp.json().get("id")
            requests.post(f"{DISCORD_API}/channels/{channel_id}/messages", headers={"Authorization": f"Bot {DISCORD_TOKEN}", "Content-Type": "application/json"}, json={"content": dm_text}, timeout=8)
    except Exception as e:
        print(f"Discord DM error: {e}")
    support_cooldowns[ip] = now
    return JSONResponse({"success": True, "ticket_id": ticket["id"]})

@app.get("/api/admin/support")
async def get_support_tickets(request: Request):
    user = get_session(request)
    if not is_admin(user):
        return JSONResponse({"error": "Unauthorized"}, status_code=403)
    return JSONResponse({"tickets": load_json_file(SUPPORT_FILE, [])})

@app.post("/api/admin/support/{ticket_id}/close")
async def close_ticket(ticket_id: int, request: Request):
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

# ─────────────────────────────────────
# PWA
# ─────────────────────────────────────
@app.get("/manifest.json")
async def manifest():
    return JSONResponse({
        "name": "KamiAI — God of Anime", "short_name": "KamiAI",
        "description": "Your ultimate anime & manga AI companion",
        "start_url": "/", "display": "standalone",
        "background_color": "#0a0a0f", "theme_color": "#ff6b35",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}
        ],
        "categories": ["entertainment", "education"]
    })

@app.get("/sw.js")
async def service_worker():
    sw_code = """
const CACHE_NAME = 'kamai-v1';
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
<style>*{margin:0;padding:0;box-sizing:border-box}body{background:#0a0a0f;color:#eee;font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;text-align:center;padding:20px}.icon{font-size:4rem;margin-bottom:20px}h1{font-size:1.5rem;color:#ff6b35;margin-bottom:10px}p{color:#666;margin-bottom:24px;line-height:1.6}button{background:linear-gradient(135deg,#ff6b35,#ff2d55);border:none;color:#fff;padding:12px 28px;border-radius:25px;font-size:1rem;cursor:pointer}</style>
</head><body><div><div class="icon">⛩️</div><h1>You're Offline, Nakama!</h1><p>KamiAI needs an internet connection.</p><button onclick="location.reload()">🔄 Try Again</button></div></body></html>"""

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)