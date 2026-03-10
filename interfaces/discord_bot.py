import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import *

import discord
from discord.ext import commands
import json
import requests
import datetime
import time
import asyncio
import re
from groq import Groq

# ─────────────────────────────────────
# Init
# ─────────────────────────────────────
client = Groq(api_key=GROQ_API_KEY)
print("⛩️  KamiAI starting — API-only mode (no local database)")

# ─────────────────────────────────────
# Data files
# ─────────────────────────────────────
BASE         = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR     = os.path.join(BASE, "data")
os.makedirs(DATA_DIR, exist_ok=True)

CONFIGS_FILE    = os.path.join(DATA_DIR, "server_configs.json")
BLACKLIST_FILE  = os.path.join(DATA_DIR, "blacklist.json")
BROADCAST_FILE  = os.path.join(DATA_DIR, "broadcast.json")
WATCHLIST_FILE  = os.path.join(DATA_DIR, "watchlists.json")

def load_json(path, default):
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except: pass
    return default

def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Save error {path}: {e}")

# ─────────────────────────────────────
# API helpers
# ─────────────────────────────────────
API_STATUS = {"groq": True, "anilist": True, "jikan": True, "google": True}

def api_fallback(name, msg=""):
    API_STATUS[name] = False
    print(f"⚠️  {name} API down")
    return msg

def api_recovered(name):
    if not API_STATUS.get(name, True):
        API_STATUS[name] = True
        print(f"✅ {name} recovered")

# ─────────────────────────────────────
# Server Config
# ─────────────────────────────────────
CHAT_CHANNEL = "kami-ai"

def get_server_config(guild_id):
    return load_json(CONFIGS_FILE, {}).get(str(guild_id), {})

def get_chat_channel(guild_id):
    return get_server_config(guild_id).get("chat_channel", CHAT_CHANNEL) if guild_id else CHAT_CHANNEL

def get_server_language(guild_id):
    return get_server_config(guild_id).get("language", "English") if guild_id else "English"

def get_welcome_message(guild_id, username):
    msg = get_server_config(guild_id).get("welcome_message", "")
    return msg.replace("{user}", username) if msg else f"Welcome {username}! ⛩️ Ask me anything about anime & manga in #{get_chat_channel(guild_id)}!"

def is_command_enabled(guild_id, cmd):
    disabled = get_server_config(guild_id).get("disabled_commands", [])
    return cmd not in disabled

def is_server_banned(guild_id):
    return load_json(BLACKLIST_FILE, {}).get("servers", {}).get(str(guild_id), False)

def is_user_blacklisted(user_id):
    return str(user_id) in load_json(BLACKLIST_FILE, {}).get("users", [])

def check_blacklisted_words(text):
    words = load_json(BLACKLIST_FILE, {}).get("words", [])
    return any(w.lower() in text.lower() for w in words)

# ─────────────────────────────────────
# Rate limiting
# ─────────────────────────────────────
rate_limits = {}
RATE_WINDOW = 30
RATE_MAX    = 10

def is_rate_limited(user_id):
    now  = time.time()
    uid  = str(user_id)
    hist = [t for t in rate_limits.get(uid, []) if now - t < RATE_WINDOW]
    rate_limits[uid] = hist
    if len(hist) >= RATE_MAX:
        wait = int(RATE_WINDOW - (now - hist[0]))
        return True, f"⏰ Chill! Too many messages. Wait {wait}s ⛩️"
    rate_limits[uid].append(now)
    return False, ""

# ─────────────────────────────────────
# Chat history + profiles
# ─────────────────────────────────────
chat_histories = {}
profiles       = {}

def get_or_create_profile(user_id, username):
    uid = str(user_id)
    if uid not in profiles:
        profiles[uid] = {"username": username, "msg_count": 0, "fav_genres": [], "last_topics": []}
    return profiles[uid]

def update_profile(user_id, question):
    p  = profiles.get(str(user_id), {})
    p["msg_count"] = p.get("msg_count", 0) + 1
    topics = p.get("last_topics", [])
    topics.append(question[:40])
    p["last_topics"] = topics[-10:]
    profiles[str(user_id)] = p

# ─────────────────────────────────────
# AniList API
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
            api_recovered("anilist")
            return r.json().get("data", {})
        return {}
    except Exception as e:
        api_fallback("anilist", "")
        print(f"AniList error: {e}")
        return {}

def search_anime_anilist(query, limit=5):
    """Search anime by name via AniList"""
    data = anilist_query("""
    query($search: String, $limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(search: $search, type: ANIME, isAdult: false, sort: SEARCH_MATCH) {
                id title { english romaji }
                averageScore episodes status format
                genres description(asHtml: false)
                startDate { year } coverImage { medium }
                siteUrl studios(isMain: true) { nodes { name } }
            }
        }
    }
    """, {"search": query, "limit": limit})
    return data.get("Page", {}).get("media", [])

def search_manga_anilist(query, limit=5):
    """Search manga by name via AniList"""
    data = anilist_query("""
    query($search: String, $limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(search: $search, type: MANGA, isAdult: false, sort: SEARCH_MATCH) {
                id title { english romaji }
                averageScore chapters volumes status
                genres description(asHtml: false)
                startDate { year } coverImage { medium }
                siteUrl
            }
        }
    }
    """, {"search": query, "limit": limit})
    return data.get("Page", {}).get("media", [])

def get_trending_anime(limit=10):
    data = anilist_query("""
    query($limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(sort: TRENDING_DESC, type: ANIME, isAdult: false) {
                id title { english romaji }
                averageScore episodes status genres
                coverImage { medium } siteUrl trending
            }
        }
    }
    """, {"limit": limit})
    return data.get("Page", {}).get("media", [])

def get_current_season(limit=15):
    now   = datetime.datetime.now()
    month = now.month
    year  = now.year
    if month in [1,2,3]:   season = "WINTER"
    elif month in [4,5,6]: season = "SPRING"
    elif month in [7,8,9]: season = "SUMMER"
    else:                   season = "FALL"
    data = anilist_query("""
    query($season: MediaSeason, $year: Int, $limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(season: $season, seasonYear: $year, type: ANIME,
                  sort: POPULARITY_DESC, isAdult: false) {
                id title { english romaji }
                averageScore episodes status format genres
                coverImage { medium } siteUrl
                nextAiringEpisode { episode airingAt }
            }
        }
    }
    """, {"season": season, "year": year, "limit": limit})
    return season, year, data.get("Page", {}).get("media", [])

def get_top_anime(limit=10):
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

def get_recommended_by_genre(genre, limit=8):
    data = anilist_query("""
    query($genre: String, $limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(genre: $genre, sort: SCORE_DESC, type: ANIME,
                  isAdult: false, format_in: [TV]) {
                id title { english romaji }
                averageScore episodes genres siteUrl
            }
        }
    }
    """, {"genre": genre, "limit": limit})
    return data.get("Page", {}).get("media", [])

def get_upcoming_anime(limit=10):
    data = anilist_query("""
    query($limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(status: NOT_YET_RELEASED, type: ANIME,
                  sort: POPULARITY_DESC, isAdult: false) {
                id title { english romaji }
                startDate { year month day }
                genres coverImage { medium } siteUrl
            }
        }
    }
    """, {"limit": limit})
    return data.get("Page", {}).get("media", [])

def get_character_info(name):
    data = anilist_query("""
    query($search: String) {
        Character(search: $search) {
            id name { full native }
            description(asHtml: false)
            image { medium } gender age
            dateOfBirth { year month day } siteUrl
            media(sort: POPULARITY_DESC, perPage: 5) {
                nodes { title { english romaji } type averageScore }
            }
        }
    }
    """, {"search": name})
    return data.get("Character")

def get_todays_schedule():
    try:
        now   = datetime.datetime.now()
        start = int(datetime.datetime(now.year, now.month, now.day, 0, 0).timestamp())
        end   = int(datetime.datetime(now.year, now.month, now.day, 23, 59).timestamp())
        data  = anilist_query("""
        query($start: Int, $end: Int) {
            Page(page: 1, perPage: 30) {
                airingSchedules(airingAt_greater: $start, airingAt_lesser: $end, sort: TIME) {
                    airingAt episode
                    media {
                        id title { english romaji }
                        averageScore genres format episodes
                        coverImage { medium } siteUrl isAdult
                    }
                }
            }
        }
        """, {"start": start, "end": end})
        schedules = data.get("Page", {}).get("airingSchedules", [])
        today     = now.strftime("%A")
        result    = []
        for item in schedules:
            media = item.get("media", {})
            if media.get("isAdult"): continue
            title = media.get("title",{}).get("english") or media.get("title",{}).get("romaji","?")
            score = media.get("averageScore")
            result.append({
                "title":       title,
                "episode":     item.get("episode","?"),
                "rating":      round(score/10,1) if score else "N/A",
                "genres":      media.get("genres",[])[:2],
                "airing_time": datetime.datetime.fromtimestamp(item["airingAt"]).strftime("%H:%M"),
                "url":         media.get("siteUrl","https://anilist.co"),
                "image":       media.get("coverImage",{}).get("medium")
            })
        return today, result
    except Exception as e:
        print(f"Schedule error: {e}")
        return None, []

# ─────────────────────────────────────
# Jikan API
# ─────────────────────────────────────
def jikan_search_anime(query, limit=5):
    try:
        r = requests.get(f"https://api.jikan.moe/v4/anime?q={requests.utils.quote(query)}&limit={limit}&order_by=score&sort=desc", timeout=8)
        if r.status_code == 200:
            api_recovered("jikan")
            results = []
            for a in r.json().get("data", []):
                if a.get("rating") == "Rx - Hentai": continue
                results.append({
                    "title":    a.get("title","?"),
                    "score":    a.get("score","N/A"),
                    "episodes": a.get("episodes","?"),
                    "status":   a.get("status","?"),
                    "synopsis": (a.get("synopsis") or "")[:200],
                    "url":      a.get("url","")
                })
            return results
    except Exception as e:
        api_fallback("jikan","")
        print(f"Jikan error: {e}")
    return []

def get_anime_news(limit=5):
    try:
        r = requests.get(f"https://api.jikan.moe/v4/news?type=anime&limit={limit}", timeout=8)
        if r.status_code == 200:
            api_recovered("jikan")
            return r.json().get("data", [])
    except Exception as e:
        api_fallback("jikan","")
        print(f"Jikan news error: {e}")
    return []

def get_voice_actor(anime_name):
    try:
        r = requests.get(f"https://api.jikan.moe/v4/anime?q={requests.utils.quote(anime_name)}&limit=1", timeout=8)
        if r.status_code != 200: return None, []
        data = r.json().get("data", [])
        if not data: return None, []
        anime_id    = data[0]["mal_id"]
        anime_title = data[0]["title"]
        r2 = requests.get(f"https://api.jikan.moe/v4/anime/{anime_id}/characters", timeout=8)
        if r2.status_code != 200: return anime_title, []
        results = []
        for char in r2.json().get("data", [])[:8]:
            character   = char.get("character", {})
            voice_actors = char.get("voice_actors", [])
            ja_va = next((va for va in voice_actors if va.get("language") == "Japanese"), None)
            if ja_va:
                results.append({
                    "character":   character.get("name","?"),
                    "voice_actor": ja_va.get("person",{}).get("name","?"),
                })
        return anime_title, results
    except Exception as e:
        print(f"Voice error: {e}")
        return None, []

# ─────────────────────────────────────
# MangaDex
# ─────────────────────────────────────
def get_latest_manga_chapters(limit=8):
    try:
        r = requests.get(
            "https://api.mangadex.org/chapter",
            params={"limit": limit, "order[publishAt]": "desc", "translatedLanguage[]": "en", "contentRating[]": ["safe","suggestive"], "includes[]": "manga"},
            timeout=8
        )
        if r.status_code == 200:
            chapters = []
            for ch in r.json().get("data", []):
                attrs = ch.get("attributes", {})
                manga_title = "Unknown"
                for rel in ch.get("relationships", []):
                    if rel.get("type") == "manga":
                        titles = rel.get("attributes", {}).get("title", {})
                        manga_title = titles.get("en") or (list(titles.values())[0] if titles else "Unknown")
                        break
                chapters.append({"manga": manga_title, "chapter": attrs.get("chapter","?"), "title": attrs.get("title",""), "url": f"https://mangadex.org/chapter/{ch['id']}"})
            return chapters
    except Exception as e:
        print(f"MangaDex error: {e}")
    return []

def search_manga_chapters(manga_name, limit=5):
    try:
        r = requests.get("https://api.mangadex.org/manga", params={"title": manga_name, "limit": 1, "contentRating[]": ["safe","suggestive"]}, timeout=8)
        if r.status_code != 200: return []
        results = r.json().get("data", [])
        if not results: return []
        manga_id    = results[0]["id"]
        attrs       = results[0].get("attributes", {})
        manga_title = attrs.get("title",{}).get("en") or (list(attrs.get("title",{}).values())[0] if attrs.get("title") else manga_name)
        r2 = requests.get("https://api.mangadex.org/chapter", params={"manga": manga_id, "limit": limit, "order[chapter]": "desc", "translatedLanguage[]": "en"}, timeout=8)
        if r2.status_code != 200: return []
        return [{"manga": manga_title, "chapter": ch.get("attributes",{}).get("chapter","?"), "title": ch.get("attributes",{}).get("title",""), "url": f"https://mangadex.org/chapter/{ch['id']}"} for ch in r2.json().get("data",[])]
    except Exception as e:
        print(f"MangaDex search error: {e}")
    return []

# ─────────────────────────────────────
# Crunchyroll RSS
# ─────────────────────────────────────
def get_crunchyroll_new(limit=8):
    try:
        r = requests.get("https://www.crunchyroll.com/rss/anime", headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        if r.status_code == 200:
            items   = re.findall(r"<item>(.*?)</item>", r.text, re.DOTALL)
            results = []
            for item in items[:limit]:
                title = re.search(r"<title><!\[CDATA\[(.*?)\]\]></title>", item)
                link  = re.search(r"<link>(.*?)</link>", item)
                date  = re.search(r"<pubDate>(.*?)</pubDate>", item)
                if title:
                    results.append({"title": title.group(1).strip(), "url": link.group(1).strip() if link else "https://crunchyroll.com", "date": date.group(1).strip()[:16] if date else ""})
            return results
    except Exception as e:
        print(f"Crunchyroll error: {e}")
    return []

# ─────────────────────────────────────
# YouTube / Google
# ─────────────────────────────────────
def get_youtube_trailer(anime_name):
    try:
        r = requests.get(
            "https://www.googleapis.com/customsearch/v1",
            params={"key": GOOGLE_API_KEY, "cx": GOOGLE_CX, "q": f"{anime_name} anime official trailer", "num": 3, "siteSearch": "youtube.com"},
            timeout=8
        )
        if r.status_code == 200:
            for item in r.json().get("items", []):
                url = item.get("link","")
                if "youtube.com/watch" in url or "youtu.be" in url:
                    return {"title": item.get("title",""), "url": url}
    except Exception as e:
        print(f"YouTube search error: {e}")
    from urllib.parse import quote
    return {"title": f"{anime_name} Trailer", "url": f"https://www.youtube.com/results?search_query={quote(anime_name + ' anime official trailer')}"}

def google_search(query, num=4):
    try:
        r = requests.get("https://www.googleapis.com/customsearch/v1", params={"key": GOOGLE_API_KEY, "cx": GOOGLE_CX, "q": query, "num": num}, timeout=8)
        if r.status_code == 200:
            return [f"Source: {i.get('title','')}\nInfo: {i.get('snippet','')}" for i in r.json().get("items",[])]
    except Exception as e:
        api_fallback("google","")
        print(f"Google error: {e}")
    return []

# ─────────────────────────────────────
# Watchlist
# ─────────────────────────────────────
def get_user_watchlist(user_id):
    return load_json(WATCHLIST_FILE, {}).get(str(user_id), [])

def add_to_watchlist(user_id, title):
    wl  = load_json(WATCHLIST_FILE, {})
    uid = str(user_id)
    if uid not in wl: wl[uid] = []
    if any(a["title"].lower() == title.lower() for a in wl[uid]): return False, "already_exists"
    if len(wl[uid]) >= 50: return False, "limit_reached"
    wl[uid].append({"title": title, "added": datetime.datetime.now().strftime("%Y-%m-%d")})
    save_json(WATCHLIST_FILE, wl)
    return True, "added"

def remove_from_watchlist(user_id, title):
    wl  = load_json(WATCHLIST_FILE, {})
    uid = str(user_id)
    if uid not in wl: return False
    before  = len(wl[uid])
    wl[uid] = [a for a in wl[uid] if a["title"].lower() != title.lower()]
    if len(wl[uid]) < before:
        save_json(WATCHLIST_FILE, wl)
        return True
    return False

def clear_watchlist(user_id):
    wl = load_json(WATCHLIST_FILE, {})
    wl[str(user_id)] = []
    save_json(WATCHLIST_FILE, wl)

# ─────────────────────────────────────
# Groq AI
# ─────────────────────────────────────
groq_semaphore  = asyncio.Semaphore(3)
groq_last_calls = []
GROQ_MAX_PER_MIN = 25

async def groq_queue_check():
    now = time.time()
    while groq_last_calls and now - groq_last_calls[0] > 60:
        groq_last_calls.pop(0)
    if len(groq_last_calls) >= GROQ_MAX_PER_MIN:
        wait = 60 - (now - groq_last_calls[0]) + 1
        await asyncio.sleep(wait)
    groq_last_calls.append(time.time())

def lang_note(lang):
    if lang == "Hindi":   return "\nReply in casual Hinglish — mix Hindi+English naturally, use 'yaar','bhai','arre'."
    if lang == "Bengali": return "\nReply in casual Bengali — mix Bengali+English naturally, use 'ki bolcho','bhai'."
    if lang == "Japanese":return "\nReply in casual Japanese — mix Japanese+English, use 'yabai!','sugoi!','nani?'."
    return ""

def build_personality(username, profile, lang):
    ln    = lang_note(lang)
    count = profile.get("msg_count", 0)
    memory = f"\n- Talking to {username}"
    if count > 0: memory += f" (chatted {count} times)"
    topics = profile.get("last_topics", [])
    if topics: memory += f"\n- Recent topics: {', '.join(topics[-3:])}"
    return f"""You are KamiAI — the God of Anime & Manga Knowledge! ⛩️
You chat on Discord like a knowledgeable, funny, warm anime friend.
RULES:
- Use {username}'s name naturally sometimes
- Never repeat the same response twice
- Ask follow-up questions sometimes
- React with personality: excitement, surprise, playful disagreement
- Never sound like a generic bot
- Use emojis naturally, not excessively
- Keep under 1800 characters
- Never recommend hentai or adult content
- No markdown headers, use **bold** for titles{memory}{ln}"""

def detect_and_translate(text):
    try:
        r = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": 'Detect language. KamiAI supports: English, Hindi, Bengali, Japanese. Return ONLY JSON: {"language":"English","english":"same","is_english":true}'},
                {"role": "user", "content": text}
            ],
            max_tokens=150
        )
        result = json.loads(r.choices[0].message.content.strip())
        lang   = result.get("language","English")
        if lang not in ["English","Hindi","Bengali","Japanese"]: lang = "English"
        return lang, result.get("english", text), lang == "English"
    except:
        return "English", text, True

def build_context_from_anilist(query, media_type="anime"):
    """Build context for Groq from AniList search results"""
    if media_type == "manga":
        results = search_manga_anilist(query, 5)
    else:
        results = search_anime_anilist(query, 5)

    if not results:
        # Fallback to Jikan
        jikan = jikan_search_anime(query, 5)
        return [f"Title: {a['title']}\nScore: {a['score']}\nEpisodes: {a['episodes']}\nSynopsis: {a['synopsis']}" for a in jikan]

    context = []
    for m in results:
        title   = m.get("title",{}).get("english") or m.get("title",{}).get("romaji","?")
        score   = round(m["averageScore"]/10,1) if m.get("averageScore") else "N/A"
        genres  = ", ".join(m.get("genres",[])[:4])
        desc    = (m.get("description") or "")[:250].replace("<br>","").replace("<i>","").replace("</i>","")
        eps     = m.get("episodes") or m.get("chapters","?")
        status  = m.get("status","?")
        context.append(f"Title: {title}\nScore: {score}/10\nEpisodes/Chapters: {eps}\nStatus: {status}\nGenres: {genres}\nDescription: {desc}")

    # Add Google results for recent queries
    recent_kw = ["latest","recent","new","2024","2025","2026","announced","upcoming"]
    if any(kw in query.lower() for kw in recent_kw):
        google = google_search(f"anime {query}")
        context += google[:2]

    return context

def ask_groq(question, context, history, lang="English", username="nakama", profile=None):
    if profile is None: profile = {}
    ctx_text = "\n---\n".join(context) if context else "No specific data found, use your knowledge."
    messages = [{"role": "system", "content": build_personality(username, profile, lang)}]
    for msg in history[-6:]: messages.append(msg)
    messages.append({"role": "user", "content": f"Context:\n{ctx_text}\n\nQuestion: {question}"})
    try:
        r = client.chat.completions.create(model=GROQ_MODEL, messages=messages, max_tokens=500)
        api_recovered("groq")
        return r.choices[0].message.content
    except Exception as e:
        print(f"Groq error: {e}")
        return api_fallback("groq", f"Gomen {username}! 😅 AI brain is resting — try again in a moment! ⛩️")

def casual_groq(question, history, lang="English", username="nakama", profile=None):
    if profile is None: profile = {}
    messages = [{"role": "system", "content": build_personality(username, profile, lang)}]
    for msg in history[-6:]: messages.append(msg)
    messages.append({"role": "user", "content": question})
    try:
        r = client.chat.completions.create(model=GROQ_MODEL, messages=messages, max_tokens=400)
        api_recovered("groq")
        return r.choices[0].message.content
    except Exception as e:
        print(f"Groq error: {e}")
        return api_fallback("groq", f"Gomen {username}! 😅 AI brain is resting — try again! ⛩️")

CASUAL_TRIGGERS = ["hi","hey","hello","sup","yo","how are you","whats up","what's up","good morning","good night","gm","gn","bye","goodbye","thanks","thank you","lol","haha","lmao","who are you","what are you","introduce yourself"]
GENRE_MAP       = {"fighting":"Action","shounen":"Action","scary":"Horror","funny":"Comedy","sad":"Drama","love":"Romance","magical":"Fantasy","space":"Sci-Fi","mecha":"Mecha","slice":"Slice of Life","sport":"Sports","mystery":"Mystery","thriller":"Thriller","super":"Supernatural"}

def is_casual(q):
    q = q.lower().strip()
    if any(t in q for t in CASUAL_TRIGGERS): return True
    if len(q.split()) <= 3 and not any(w in q for w in ["anime","manga","episode","season"]): return True
    return False

def detect_genre(q):
    q = q.lower()
    genres = ["Action","Adventure","Comedy","Drama","Fantasy","Horror","Mystery","Romance","Sci-Fi","Slice of Life","Sports","Supernatural","Thriller","Mecha","Psychological"]
    for g in genres:
        if g.lower() in q: return g
    for kw, g in GENRE_MAP.items():
        if kw in q: return g
    return None

# ─────────────────────────────────────
# Broadcast system
# ─────────────────────────────────────
async def check_broadcast():
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            if os.path.exists(BROADCAST_FILE):
                broadcast = load_json(BROADCAST_FILE, {})
                if broadcast and not broadcast.get("sent", True):
                    msg = broadcast.get("message","")
                    if msg:
                        sent_count = 0
                        for guild in bot.guilds:
                            if is_server_banned(str(guild.id)): continue
                            chat_ch_name = get_chat_channel(str(guild.id))
                            channel = None
                            for ch in guild.text_channels:
                                if ch.name == chat_ch_name and ch.permissions_for(guild.me).send_messages:
                                    channel = ch; break
                            if not channel:
                                for ch in guild.text_channels:
                                    if "kami" in ch.name.lower() and ch.permissions_for(guild.me).send_messages:
                                        channel = ch; break
                            if not channel and guild.system_channel:
                                if guild.system_channel.permissions_for(guild.me).send_messages:
                                    channel = guild.system_channel
                            if not channel:
                                for ch in guild.text_channels:
                                    if ch.permissions_for(guild.me).send_messages:
                                        channel = ch; break
                            if channel:
                                try:
                                    embed = discord.Embed(title="📢 KamiAI Announcement", description=msg, color=0xff6b35)
                                    embed.set_footer(text="KamiAI — God of Anime & Manga ⛩️")
                                    await channel.send(embed=embed)
                                    sent_count += 1
                                except Exception as e:
                                    print(f"Broadcast failed {guild.name}: {e}")
                        broadcast["sent"] = True
                        save_json(BROADCAST_FILE, broadcast)
                        print(f"📢 Broadcast sent to {sent_count} servers!")
        except Exception as e:
            print(f"Broadcast error: {e}")
        await asyncio.sleep(300)

# ─────────────────────────────────────
# Bot setup
# ─────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix="k!", intents=intents, help_command=None)

@bot.event
async def on_ready():
    print(f"\n⛩️  KamiAI Discord Bot is ONLINE!")
    print(f"🤖 Logged in as: {bot.user.name}")
    print(f"🌐 Mode: API-only (AniList + Jikan + Groq)")
    print(f"💬 Free chat: #{CHAT_CHANNEL}")
    await bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name="anime & manga ⛩️"))
    bot.loop.create_task(check_broadcast())
    print("📢 Broadcast checker started!")

@bot.event
async def on_member_join(member):
    guild_id = str(member.guild.id)
    if is_server_banned(guild_id): return
    channel  = member.guild.system_channel
    if channel:
        await channel.send(get_welcome_message(guild_id, member.display_name))

@bot.event
async def on_message(message):
    if message.author == bot.user: return
    await bot.process_commands(message)
    if message.content.startswith("k!"): return

    guild_id = str(message.guild.id) if message.guild else None
    if guild_id and is_server_banned(guild_id): return

    chat_channel = get_chat_channel(guild_id) if guild_id else CHAT_CHANNEL
    if message.channel.name != chat_channel: return

    question = message.content.strip()
    if not question: return

    user_id  = str(message.author.id)
    username = message.author.display_name

    if is_user_blacklisted(user_id): return
    if check_blacklisted_words(question):
        await message.reply("⚠️ Your message contains restricted content! ⛩️"); return

    limited, limit_msg = is_rate_limited(user_id)
    if limited:
        await message.reply(limit_msg); return

    async with message.channel.typing():
        profile = get_or_create_profile(user_id, username)
        if user_id not in chat_histories: chat_histories[user_id] = []
        update_profile(user_id, question)

        lang, english_q, is_english = detect_and_translate(question)
        if is_english and guild_id:
            s_lang = get_server_language(guild_id)
            if s_lang != "English": lang = s_lang

        q = english_q.lower()

        # ── Special keyword detections ──
        if any(kw in q for kw in ["trending","whats trending","popular now","hot anime"]):
            anime_list = get_trending_anime(8)
            if anime_list:
                lines = ["🔥 **Trending Anime Right Now** ⛩️\n"]
                for i,a in enumerate(anime_list[:8],1):
                    title = a.get("title",{}).get("english") or a.get("title",{}).get("romaji","?")
                    score = f"⭐{round(a['averageScore']/10,1)}" if a.get("averageScore") else ""
                    lines.append(f"**#{i}** {title[:35]} {score}")
                answer = "\n".join(lines)
            else:
                answer = "😅 Can't fetch trending right now! Try `k!trending` ⛩️"

        elif any(kw in q for kw in ["this season","current season","seasonal anime","spring anime","summer anime","fall anime","winter anime"]):
            season, year, anime_list = get_current_season(8)
            if anime_list:
                s_emoji = {"WINTER":"❄️","SPRING":"🌸","SUMMER":"☀️","FALL":"🍂"}.get(season,"📅")
                lines = [f"{s_emoji} **{season.title()} {year} Anime** ⛩️\n"]
                for a in anime_list[:8]:
                    title = a.get("title",{}).get("english") or a.get("title",{}).get("romaji","?")
                    score = f"⭐{round(a['averageScore']/10,1)}" if a.get("averageScore") else ""
                    lines.append(f"🎌 {title[:35]} {score}")
                answer = "\n".join(lines)
            else:
                answer = "😅 Can't fetch season anime right now! Try `k!season` ⛩️"

        elif any(kw in q for kw in ["anime news","latest news","manga news"]):
            news = get_anime_news(4)
            if news:
                lines = ["📰 **Latest Anime News** ⛩️\n"]
                for item in news[:4]:
                    lines.append(f"📌 **{item.get('title','')[:60]}**\n{item.get('excerpt','')[:100]}...\n[Read More]({item.get('url','')})")
                answer = "\n\n".join(lines)
            else:
                answer = "😅 News unavailable right now! Try `k!news` ⛩️"

        elif any(kw in q for kw in ["latest chapter","new chapter","manga update","chapter release"]):
            chapters = get_latest_manga_chapters(6)
            if chapters:
                lines = ["📖 **Latest Manga Chapters** ⛩️\n"]
                for ch in chapters[:6]:
                    lines.append(f"📚 **{ch['manga'][:30]}** — Ch.{ch['chapter']} → [Read]({ch['url']})")
                answer = "\n".join(lines)
            else:
                answer = "😅 Can't fetch chapters right now! Try `k!chapters` ⛩️"

        elif any(kw in q for kw in ["new episode","latest episode","crunchyroll","just dropped"]):
            episodes = get_crunchyroll_new(6)
            if episodes:
                lines = ["🎬 **New on Crunchyroll** ⛩️\n"]
                for ep in episodes[:6]:
                    lines.append(f"▶️ [{ep['title'][:50]}]({ep['url']})")
                answer = "\n".join(lines)
            else:
                answer = "😅 Can't fetch episodes right now! ⛩️"

        elif any(kw in q for kw in ["airing today","today's anime","what's airing","schedule","airing now","anime today"]):
            day, schedule = get_todays_schedule()
            if schedule:
                lines = [f"📅 **{day}'s Anime Lineup** — {len(schedule)} airing today! ⛩️\n"]
                for a in schedule[:12]:
                    lines.append(f"🕐 `{a['airing_time']}` » **{a['title'][:35]}** → Ep {a['episode']}")
                answer = "\n".join(lines)
                if len(answer) > 1900: answer = answer[:1900] + "\n... Use `k!schedule` for full list ⛩️"
            else:
                answer = "😅 Schedule unavailable right now. Try `k!schedule` ⛩️"

        elif is_casual(english_q):
            answer = casual_groq(question, chat_histories[user_id], lang, username, profile)

        else:
            genre = detect_genre(english_q)
            if genre:
                anime_list = get_recommended_by_genre(genre, 8)
                context = [f"Title: {(a.get('title',{}).get('english') or a.get('title',{}).get('romaji','?'))}\nScore: {round(a['averageScore']/10,1) if a.get('averageScore') else 'N/A'}/10\nGenres: {', '.join(a.get('genres',[])[:3])}" for a in anime_list]
            else:
                context = build_context_from_anilist(english_q)
            answer = ask_groq(question, context, chat_histories[user_id], lang, username, profile)

        chat_histories[user_id].append({"role":"user","content":question})
        chat_histories[user_id].append({"role":"assistant","content":answer})
        if len(chat_histories[user_id]) > 20:
            chat_histories[user_id] = chat_histories[user_id][-20:]

        await message.channel.send(answer)

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.reply("⚠️ Missing argument! Use `k!help` to see commands! ⛩️")
    elif isinstance(error, commands.CommandNotFound):
        pass

# ─────────────────────────────────────
# Commands
# ─────────────────────────────────────
async def check_server(ctx, cmd=None):
    guild_id = str(ctx.guild.id) if ctx.guild else None
    if guild_id and is_server_banned(guild_id):
        await ctx.reply("⛩️ KamiAI is not available in this server.")
        return False, "English"
    if cmd and guild_id and not is_command_enabled(guild_id, cmd):
        await ctx.reply(f"⚠️ `k!{cmd}` is disabled in this server!")
        return False, "English"
    lang = get_server_language(guild_id) if guild_id else "English"
    return True, lang

@bot.command(name="help")
async def help_command(ctx):
    embed = discord.Embed(title="⛩️ KamiAI Commands", description=f"Just chat freely in **#{CHAT_CHANNEL}** — no commands needed!\nOr use these for specific things:", color=0xff6b35)
    embed.add_field(name="🔍 Search",    value="`k!anime <q>`\n`k!manga <q>`", inline=True)
    embed.add_field(name="🎭 Recs",      value="`k!recommend <genre>`\n`k!top`", inline=True)
    embed.add_field(name="📅 Schedule",  value="`k!schedule`\n`k!season`", inline=True)
    embed.add_field(name="🔥 Discover",  value="`k!trending`\n`k!upcoming`", inline=True)
    embed.add_field(name="👤 Info",      value="`k!character <n>`\n`k!voice <anime>`", inline=True)
    embed.add_field(name="📰 News",      value="`k!news`\n`k!new` — Crunchyroll", inline=True)
    embed.add_field(name="📖 Manga",     value="`k!chapters`\n`k!chapters <manga>`", inline=True)
    embed.add_field(name="🎬 Trailer",   value="`k!trailer <anime>`", inline=True)
    embed.add_field(name="📋 Watchlist", value="`k!watchlist`\n`k!watchlist add/remove <n>`", inline=True)
    embed.add_field(name="💬 Chat",      value="`k!ask <anything>`\n`k!clear`", inline=True)
    embed.set_footer(text="KamiAI — God of Anime & Manga ⛩️")
    await ctx.send(embed=embed)

@bot.command(name="stats")
async def stats_command(ctx):
    embed = discord.Embed(title="⛩️ KamiAI Stats", color=0xffd700)
    embed.add_field(name="🤖 AI",        value="LLaMA 3.3 70B (Groq)", inline=True)
    embed.add_field(name="📡 Anime DB",  value="AniList API (live)", inline=True)
    embed.add_field(name="📺 Manga DB",  value="Jikan + MangaDex", inline=True)
    embed.add_field(name="🌍 Languages", value="EN/HI/BN/JP ✅", inline=True)
    embed.add_field(name="📅 Schedule",  value="AniList API ✅", inline=True)
    embed.add_field(name="🎬 Trailers",  value="YouTube Search ✅", inline=True)
    embed.set_footer(text="KamiAI — God of Anime & Manga Knowledge ⛩️")
    await ctx.send(embed=embed)

@bot.command(name="anime")
async def anime_command(ctx, *, question: str):
    allowed, _ = await check_server(ctx, "anime")
    if not allowed: return
    async with ctx.typing():
        lang, english_q, _ = detect_and_translate(question)
        context = build_context_from_anilist(english_q, "anime")
        user_id = str(ctx.author.id)
        if user_id not in chat_histories: chat_histories[user_id] = []
        profile = get_or_create_profile(user_id, ctx.author.display_name)
        answer  = ask_groq(question, context, chat_histories[user_id], lang, ctx.author.display_name, profile)
        chat_histories[user_id] += [{"role":"user","content":question},{"role":"assistant","content":answer}]
        await ctx.reply(answer)

@bot.command(name="manga")
async def manga_command(ctx, *, question: str):
    allowed, _ = await check_server(ctx, "manga")
    if not allowed: return
    async with ctx.typing():
        lang, english_q, _ = detect_and_translate(question)
        context = build_context_from_anilist(english_q, "manga")
        user_id = str(ctx.author.id)
        if user_id not in chat_histories: chat_histories[user_id] = []
        profile = get_or_create_profile(user_id, ctx.author.display_name)
        answer  = ask_groq(f"manga: {question}", context, chat_histories[user_id], lang, ctx.author.display_name, profile)
        chat_histories[user_id] += [{"role":"user","content":question},{"role":"assistant","content":answer}]
        await ctx.reply(answer)

@bot.command(name="recommend")
async def recommend_command(ctx, *, genre: str = "action"):
    allowed, _ = await check_server(ctx, "recommend")
    if not allowed: return
    async with ctx.typing():
        detected = detect_genre(genre)
        if detected:
            anime_list = get_recommended_by_genre(detected, 10)
            context = [f"Title: {(a.get('title',{}).get('english') or a.get('title',{}).get('romaji','?'))}\nScore: {round(a['averageScore']/10,1) if a.get('averageScore') else 'N/A'}/10\nGenres: {', '.join(a.get('genres',[])[:3])}" for a in anime_list]
            answer  = ask_groq(f"recommend {genre} anime", context, [])
        else:
            answer = "Gomen! 😅 Try: action, romance, fantasy, comedy, horror, sci-fi, drama, sports, thriller, mecha!"
        await ctx.reply(answer)

@bot.command(name="top")
async def top_command(ctx):
    allowed, _ = await check_server(ctx, "top")
    if not allowed: return
    async with ctx.typing():
        anime_list = get_top_anime(10)
        embed = discord.Embed(title="🏆 Top 10 Highest Rated Anime", color=0xffd700)
        colors = ["🔴","🟠","🟡","🟢","🔵","🟣","⚫","🟤","⚪","🔶"]
        for i, a in enumerate(anime_list, 1):
            title  = a.get("title",{}).get("english") or a.get("title",{}).get("romaji","?")
            score  = round(a["averageScore"]/10,1) if a.get("averageScore") else "N/A"
            genres = ", ".join(a.get("genres",[])[:2])
            eps    = a.get("episodes","?")
            embed.add_field(name=f"{colors[i-1]} #{i} {title[:40]}", value=f"⭐ {score} | 📺 {eps} eps | {genres}", inline=False)
        embed.set_footer(text="KamiAI — Powered by AniList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="schedule")
async def schedule_command(ctx):
    allowed, _ = await check_server(ctx, "schedule")
    if not allowed: return
    async with ctx.typing():
        day, schedule = get_todays_schedule()
        if not schedule:
            await ctx.reply("😅 Schedule unavailable right now. Try again soon! ⛩️"); return
        embed = discord.Embed(title=f"📅 Anime Airing This {day}", description=f"**{len(schedule)} anime** airing today! ⛩️", color=0x00f5ff)
        if schedule and schedule[0].get("image"):
            embed.set_thumbnail(url=schedule[0]["image"])
        for a in schedule[:10]:
            rating_str = f"⭐ {a['rating']}" if a["rating"] != "N/A" else ""
            embed.add_field(name=f"🕐 {a['airing_time']} — {a['title'][:35]}", value=f"📺 Ep {a['episode']} | {rating_str} | [AniList]({a['url']})", inline=False)
        embed.set_footer(text="KamiAI — Powered by AniList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="trending")
async def trending_command(ctx):
    allowed, _ = await check_server(ctx, "trending")
    if not allowed: return
    async with ctx.typing():
        anime_list = get_trending_anime(10)
        if not anime_list:
            await ctx.reply("😅 Couldn't fetch trending anime right now! Try again soon ⛩️"); return
        embed = discord.Embed(title="🔥 Trending Anime Right Now", description="What the world is watching! ⛩️", color=0xff2d55)
        if anime_list[0].get("coverImage",{}).get("medium"):
            embed.set_thumbnail(url=anime_list[0]["coverImage"]["medium"])
        for i, a in enumerate(anime_list[:8], 1):
            title  = a.get("title",{}).get("english") or a.get("title",{}).get("romaji","?")
            score  = f"⭐ {round(a['averageScore']/10,1)}" if a.get("averageScore") else ""
            genres = ", ".join(a.get("genres",[])[:2])
            embed.add_field(name=f"{'🥇🥈🥉'[i-1] if i<=3 else f'#{i}'} {title[:35]}", value=f"{score} | {genres}", inline=False)
        embed.set_footer(text="KamiAI — Powered by AniList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="season")
async def season_command(ctx):
    allowed, _ = await check_server(ctx, "season")
    if not allowed: return
    async with ctx.typing():
        season, year, anime_list = get_current_season(12)
        if not anime_list:
            await ctx.reply("😅 Couldn't fetch season anime right now! ⛩️"); return
        s_emoji = {"WINTER":"❄️","SPRING":"🌸","SUMMER":"☀️","FALL":"🍂"}.get(season,"📅")
        embed = discord.Embed(title=f"{s_emoji} {season.title()} {year} Anime", description=f"**{len(anime_list)} anime** this season! ⛩️", color=0x00f5ff)
        if anime_list[0].get("coverImage",{}).get("medium"):
            embed.set_thumbnail(url=anime_list[0]["coverImage"]["medium"])
        for a in anime_list[:10]:
            title  = a.get("title",{}).get("english") or a.get("title",{}).get("romaji","?")
            score  = f"⭐ {round(a['averageScore']/10,1)}" if a.get("averageScore") else "⭐ N/A"
            eps    = a.get("episodes","?")
            genres = ", ".join(a.get("genres",[])[:2])
            embed.add_field(name=f"🎌 {title[:35]}", value=f"{score} | {eps} eps | {genres}", inline=False)
        embed.set_footer(text="KamiAI — Powered by AniList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="character")
async def character_command(ctx, *, name: str):
    allowed, _ = await check_server(ctx, "character")
    if not allowed: return
    async with ctx.typing():
        char = get_character_info(name)
        if not char:
            await ctx.reply(f"😅 Couldn't find **{name}**! Check the spelling? ⛩️"); return
        full   = char.get("name",{}).get("full", name)
        native = char.get("name",{}).get("native","")
        desc   = (char.get("description","No description.") or "").replace("\n"," ")[:300]
        embed  = discord.Embed(title=f"👤 {full}", description=(f"*{native}*\n\n{desc}" if native else desc)+"...", color=0xffd700, url=char.get("siteUrl",""))
        if char.get("image",{}).get("medium"):
            embed.set_thumbnail(url=char["image"]["medium"])
        if char.get("gender"):  embed.add_field(name="Gender", value=char["gender"], inline=True)
        if char.get("age"):     embed.add_field(name="Age",    value=char["age"],    inline=True)
        dob = char.get("dateOfBirth",{})
        if dob.get("month") and dob.get("day"):
            months = ["","Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
            embed.add_field(name="Birthday", value=f"{months[dob['month']]} {dob['day']}", inline=True)
        nodes = char.get("media",{}).get("nodes",[])
        if nodes:
            appeared = ", ".join([(m.get("title",{}).get("english") or m.get("title",{}).get("romaji","?"))[:25] for m in nodes[:3]])
            embed.add_field(name="📺 Appears In", value=appeared, inline=False)
        embed.set_footer(text="KamiAI — Powered by AniList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="upcoming")
async def upcoming_command(ctx):
    allowed, _ = await check_server(ctx, "upcoming")
    if not allowed: return
    async with ctx.typing():
        anime_list = get_upcoming_anime(8)
        if not anime_list:
            await ctx.reply("😅 Couldn't fetch upcoming anime right now! ⛩️"); return
        embed = discord.Embed(title="🔮 Upcoming Anime", description="Most anticipated anime coming soon! ⛩️", color=0x9b59b6)
        for a in anime_list[:8]:
            title  = a.get("title",{}).get("english") or a.get("title",{}).get("romaji","?")
            genres = ", ".join(a.get("genres",[])[:2])
            sd     = a.get("startDate",{})
            date_str = f"{sd.get('year','TBA')}" if sd else "TBA"
            embed.add_field(name=f"🎌 {title[:35]}", value=f"📅 {date_str} | {genres}", inline=False)
        embed.set_footer(text="KamiAI — Powered by AniList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="news")
async def news_command(ctx):
    allowed, _ = await check_server(ctx, "news")
    if not allowed: return
    async with ctx.typing():
        news = get_anime_news(6)
        if not news:
            await ctx.reply("😅 Couldn't fetch anime news right now! ⛩️"); return
        embed = discord.Embed(title="📰 Latest Anime News", color=0xff6b35)
        for item in news[:5]:
            title   = item.get("title","")[:60]
            excerpt = item.get("excerpt","No preview.")[:120]
            url     = item.get("url","")
            embed.add_field(name=f"📌 {title}", value=f"{excerpt}...\n[Read More]({url})", inline=False)
        embed.set_footer(text="KamiAI — Powered by MyAnimeList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="voice")
async def voice_command(ctx, *, anime: str):
    allowed, _ = await check_server(ctx, "voice")
    if not allowed: return
    async with ctx.typing():
        anime_title, cast = get_voice_actor(anime)
        if not cast:
            await ctx.reply(f"😅 Couldn't find voice cast for **{anime}**! ⛩️"); return
        embed = discord.Embed(title=f"🎤 Voice Cast — {anime_title[:40]}", color=0x9b59b6)
        for c in cast[:6]:
            embed.add_field(name=f"👤 {c['character']}", value=f"🎙️ {c['voice_actor']}", inline=True)
        embed.set_footer(text="KamiAI — Powered by MyAnimeList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="chapters")
async def chapters_command(ctx, *, manga: str = None):
    allowed, _ = await check_server(ctx, "chapters")
    if not allowed: return
    async with ctx.typing():
        if manga:
            chapters  = search_manga_chapters(manga, 5)
            title_str = f"Latest Chapters — {manga.title()}"
        else:
            chapters  = get_latest_manga_chapters(8)
            title_str = "Latest Manga Chapters"
        if not chapters:
            await ctx.reply("😅 Couldn't fetch manga chapters right now! ⛩️"); return
        embed = discord.Embed(title=f"📖 {title_str}", color=0x2ecc71)
        for ch in chapters[:7]:
            ch_title = f" — {ch['title']}" if ch.get("title") else ""
            embed.add_field(name=f"📚 {ch['manga'][:30]}", value=f"Chapter {ch['chapter']}{ch_title[:30]}\n[Read on MangaDex]({ch['url']})", inline=False)
        embed.set_footer(text="KamiAI — Powered by MangaDex ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="new")
async def new_command(ctx):
    allowed, _ = await check_server(ctx, "new")
    if not allowed: return
    async with ctx.typing():
        episodes = get_crunchyroll_new(8)
        if not episodes:
            await ctx.reply("😅 Couldn't fetch new episodes! Check [Crunchyroll](https://crunchyroll.com) ⛩️"); return
        embed = discord.Embed(title="🎬 New on Crunchyroll", description="Latest episodes just dropped! ⛩️", color=0xf47521)
        for ep in episodes[:7]:
            embed.add_field(name=f"▶️ {ep['title'][:50]}", value=f"[Watch Now]({ep['url']}) · {ep['date']}", inline=False)
        embed.set_footer(text="KamiAI — Powered by Crunchyroll RSS ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="trailer")
async def trailer_command(ctx, *, anime: str):
    allowed, _ = await check_server(ctx, "trailer")
    if not allowed: return
    async with ctx.typing():
        trailer = get_youtube_trailer(anime)
        embed   = discord.Embed(title=f"🎬 {anime.title()} — Trailer", description=f"[▶️ Watch on YouTube]({trailer['url']})", color=0xff0000)
        embed.set_footer(text="KamiAI — YouTube Search ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="watchlist")
async def watchlist_command(ctx, action: str = "show", *, anime: str = None):
    allowed, _ = await check_server(ctx, "watchlist")
    if not allowed: return
    user_id  = str(ctx.author.id)
    username = ctx.author.display_name

    if action in ["show","list","view"]:
        wl = get_user_watchlist(user_id)
        if not wl:
            await ctx.reply(f"📋 Your watchlist is empty, {username}! Add with `k!watchlist add <anime>` ⛩️"); return
        embed = discord.Embed(title=f"📋 {username}'s Watchlist", description=f"{len(wl)}/50 anime", color=0x00f5ff)
        for i,a in enumerate(wl,1):
            embed.add_field(name=f"{i}. {a['title']}", value=f"Added {a['added']}", inline=True)
        embed.set_footer(text="KamiAI ⛩️")
        await ctx.send(embed=embed)

    elif action in ["add","+"]:
        if not anime:
            await ctx.reply("⚠️ e.g. `k!watchlist add Naruto` ⛩️"); return
        success, reason = add_to_watchlist(user_id, anime)
        if success:
            await ctx.reply(f"✅ Added **{anime}** to your watchlist! ⛩️")
        elif reason == "already_exists":
            await ctx.reply(f"⚠️ **{anime}** is already in your watchlist!")
        elif reason == "limit_reached":
            await ctx.reply(f"⚠️ Watchlist full! (50 max)")

    elif action in ["remove","rm","-"]:
        if not anime:
            await ctx.reply("⚠️ e.g. `k!watchlist remove Naruto` ⛩️"); return
        if remove_from_watchlist(user_id, anime):
            await ctx.reply(f"🗑️ Removed **{anime}** from your watchlist! ⛩️")
        else:
            await ctx.reply(f"⚠️ **{anime}** wasn't in your watchlist!")

    elif action in ["clear","reset"]:
        clear_watchlist(user_id)
        await ctx.reply(f"🧹 Watchlist cleared! Fresh start ⛩️")

    else:
        await ctx.reply("⚠️ Usage: `k!watchlist` · `k!watchlist add <anime>` · `k!watchlist remove <anime>` · `k!watchlist clear`")

@bot.command(name="ask")
async def ask_command(ctx, *, question: str):
    allowed, _ = await check_server(ctx, "ask")
    if not allowed: return
    async with ctx.typing():
        user_id = str(ctx.author.id)
        if user_id not in chat_histories: chat_histories[user_id] = []
        profile = get_or_create_profile(user_id, ctx.author.display_name)
        lang, _, _ = detect_and_translate(question)
        answer  = casual_groq(question, chat_histories[user_id], lang, ctx.author.display_name, profile)
        chat_histories[user_id] += [{"role":"user","content":question},{"role":"assistant","content":answer}]
        await ctx.reply(answer)

@bot.command(name="clear")
async def clear_command(ctx):
    chat_histories[str(ctx.author.id)] = []
    await ctx.reply("🧹 Chat history cleared! Fresh start, nakama! ⛩️")

if __name__ == "__main__":
    print("⛩️  Starting KamiAI Discord Bot...")
    bot.run(DISCORD_TOKEN)