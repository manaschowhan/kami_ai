import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import *

import discord
from discord.ext import commands
import pickle
import json
import faiss
import requests
import datetime
import time
import asyncio
from sentence_transformers import SentenceTransformer
from groq import Groq

# ─────────────────────────────────────
# Load KamiAI Database
# RAM FIX: anime_data.json NOT loaded here
# Saves ~300MB RAM on free hosting
# FAISS index + documents + genre lists only
# ─────────────────────────────────────
print("⛩️  Loading KamiAI database...")
index = faiss.read_index(FAISS_INDEX_PATH)
with open(DOCUMENTS_PATH, "rb") as f:
    documents = pickle.load(f)
with open(TOP_ANIME_PATH, "r", encoding="utf-8") as f:
    top_anime_by_genre = json.load(f)

print(f"⚡ FAISS index loaded: {index.ntotal:,} entries!")

model  = SentenceTransformer(EMBEDDING_MODEL)
client = Groq(api_key=GROQ_API_KEY)

# ─────────────────────────────────────
# Groq Request Queue (rate limit fix)
# Free tier = 30 req/min max
# ─────────────────────────────────────
groq_semaphore  = asyncio.Semaphore(3)
groq_last_calls = []
GROQ_MAX_PER_MIN = 25

async def groq_queue_check():
    now = time.time()
    while groq_last_calls and now - groq_last_calls[0] > 60:
        groq_last_calls.pop(0)
    if len(groq_last_calls) >= GROQ_MAX_PER_MIN:
        wait_time = 60 - (now - groq_last_calls[0]) + 1
        print(f"⚠️  Groq rate limit approaching — waiting {wait_time:.1f}s")
        await asyncio.sleep(wait_time)
    groq_last_calls.append(time.time())

# ─────────────────────────────────────
# API Status Tracker (fallback system)
# ─────────────────────────────────────
API_STATUS = {"groq": True, "anilist": True, "jikan": True, "google": True}

def api_fallback(api_name, fallback_msg):
    API_STATUS[api_name] = False
    print(f"⚠️  {api_name} API appears down")
    return fallback_msg

def api_recovered(api_name):
    if not API_STATUS.get(api_name, True):
        API_STATUS[api_name] = True
        print(f"✅ {api_name} API recovered")

# ─────────────────────────────────────
# Server Config Loader
# Reads from data/server_configs.json
# saved by the web dashboard
# ─────────────────────────────────────
CONFIGS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "server_configs.json")
BLACKLIST_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "blacklist.json")

def load_server_configs():
    try:
        if os.path.exists(CONFIGS_FILE):
            with open(CONFIGS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        print(f"⚠️  Could not load server configs: {e}")
    return {}

def load_blacklist():
    try:
        if os.path.exists(BLACKLIST_FILE):
            with open(BLACKLIST_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        print(f"⚠️  Could not load blacklist: {e}")
    return {"words": [], "users": []}

def get_server_config(guild_id: str) -> dict:
    """Get config for a specific server, reload from file each time"""
    configs = load_server_configs()
    return configs.get(str(guild_id), {})

def is_command_enabled(guild_id: str, command: str) -> bool:
    """Check if a command is enabled for this server"""
    config = get_server_config(guild_id)
    commands_config = config.get("commands", {})
    # Default: all commands enabled
    return commands_config.get(command, True)

def is_server_banned(guild_id: str) -> bool:
    """Check if this server is banned from using the bot"""
    config = get_server_config(guild_id)
    return config.get("banned", False)

def get_chat_channel(guild_id: str) -> str:
    """Get the configured chat channel for this server"""
    config = get_server_config(guild_id)
    return config.get("chat_channel", "kami-ai").strip().lstrip("#")

def get_server_language(guild_id: str) -> str:
    """Get the configured language for this server"""
    config = get_server_config(guild_id)
    return config.get("language", "English")

def get_welcome_message(guild_id: str, member_name: str) -> str:
    """Get the configured welcome message"""
    config   = get_server_config(guild_id)
    template = config.get("welcome_message", "").strip()
    if template:
        return template.replace("{user}", f"**{member_name}**")
    # Default welcome
    return (f"⛩️ Yo **{member_name}**! Welcome to the server, nakama! 🎉\n"
            f"I'm **KamiAI** — your anime & manga AI buddy!\n"
            f"Chat with me in **#kami-ai** or use `k!help` for commands! 🔥")

def is_user_blacklisted(user_id: str) -> bool:
    """Check if a user is blacklisted"""
    bl = load_blacklist()
    return str(user_id) in bl.get("users", [])

def check_blacklisted_words(text: str) -> bool:
    """Returns True if message contains blacklisted words"""
    bl    = load_blacklist()
    lower = text.lower()
    return any(w.lower() in lower for w in bl.get("words", []))

chat_histories = {}   # user_id -> list of messages
user_profiles  = {}   # user_id -> {name, first_seen, msg_count, fav_genres}
rate_limits    = {}   # user_id -> [timestamps]
user_cooldowns = {}   # user_id -> cooldown_until timestamp
CHAT_CHANNEL   = "kami-ai"

RATE_LIMIT_MESSAGES = 5    # max messages
RATE_LIMIT_SECONDS  = 15   # per X seconds
COOLDOWN_SECONDS    = 30   # cooldown after hitting limit

def is_rate_limited(user_id):
    now = time.time()
    if user_id in user_cooldowns:
        if now < user_cooldowns[user_id]:
            remaining = int(user_cooldowns[user_id] - now)
            return True, f"\u23f3 Chillax nakama! Sending too fast! Try again in **{remaining}s** \u26e9\ufe0f"
        else:
            del user_cooldowns[user_id]
    if user_id not in rate_limits:
        rate_limits[user_id] = []
    rate_limits[user_id] = [t for t in rate_limits[user_id] if now - t < RATE_LIMIT_SECONDS]
    if len(rate_limits[user_id]) >= RATE_LIMIT_MESSAGES:
        user_cooldowns[user_id] = now + COOLDOWN_SECONDS
        rate_limits[user_id]    = []
        return True, f"\U0001f6ab Woah slow down! Hit the message limit! Cooldown: **{COOLDOWN_SECONDS}s** \u26e9\ufe0f"
    rate_limits[user_id].append(now)
    return False, ""

def get_or_create_profile(user_id, username):
    if user_id not in user_profiles:
        user_profiles[user_id] = {
            "name":        username,
            "first_seen":  datetime.datetime.now().strftime("%Y-%m-%d"),
            "msg_count":   0,
            "fav_genres":  [],
            "last_topics": []
        }
    else:
        user_profiles[user_id]["name"] = username
    return user_profiles[user_id]

def update_profile(user_id, question):
    if user_id not in user_profiles: return
    profile = user_profiles[user_id]
    profile["msg_count"] += 1
    profile["last_topics"].append(question[:60])
    if len(profile["last_topics"]) > 5: profile["last_topics"].pop(0)
    genre_map = {"action":"action","romance":"romance","comedy":"comedy","horror":"horror",
                 "isekai":"isekai","fantasy":"fantasy","sports":"sports","mecha":"mecha","shounen":"shounen"}
    for kw, genre in genre_map.items():
        if kw in question.lower() and genre not in profile["fav_genres"]:
            profile["fav_genres"].append(genre)
            if len(profile["fav_genres"]) > 5: profile["fav_genres"].pop(0)

# ─────────────────────────────────────
# Discord Bot Setup
# ─────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix="k!", intents=intents, help_command=None)

# ─────────────────────────────────────
# Language Detection
# ─────────────────────────────────────
def detect_and_translate(text):
    try:
        response = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": """Detect language and translate to English if needed.
                    KamiAI ONLY supports: English, Hindi, Bengali, Japanese.
                    If any OTHER language, treat as English.
                    Return ONLY JSON:
                    {"language": "Hindi", "english": "translated", "is_english": false}
                    or {"language": "English", "english": "same", "is_english": true}"""
                },
                {"role": "user", "content": text}
            ],
            max_tokens=200
        )
        result = json.loads(response.choices[0].message.content.strip())
        supported = ["English", "Hindi", "Bengali", "Japanese"]
        language  = result.get("language", "English")
        if language not in supported:
            language = "English"
        return language, result.get("english", text), language == "English"
    except:
        return "English", text, True

# ─────────────────────────────────────
# Google Search
# ─────────────────────────────────────
def google_search(query, num_results=4):
    try:
        url = "https://www.googleapis.com/customsearch/v1"
        params = {"key": GOOGLE_API_KEY, "cx": GOOGLE_CX, "q": query, "num": num_results}
        response = requests.get(url, params=params, timeout=8)
        if response.status_code == 200:
            results = []
            for item in response.json().get("items", []):
                results.append(f"Source: {item.get('title','')}\nInfo: {item.get('snippet','')}")
            return results
    except Exception as e:
        api_fallback("google", "")
        print(f"Google error: {e}")
    return []

def live_jikan_search(query, limit=5):
    try:
        url = f"https://api.jikan.moe/v4/anime?q={query}&limit={limit}&order_by=score&sort=desc"
        response = requests.get(url, timeout=8)
        if response.status_code == 200:
            api_recovered("jikan")
            results = []
            for anime in response.json().get("data", []):
                if anime.get("rating") in ["Rx - Hentai"]:
                    continue
                results.append(f"Title: {anime.get('title')}\nScore: {anime.get('score')}\nEpisodes: {anime.get('episodes')}\nStatus: {anime.get('status')}\nYear: {anime.get('year')}\nSynopsis: {(anime.get('synopsis') or '')[:200]}")
            return results
    except: pass
    return []

def is_weak_context(context):
    return not context or len(" ".join(context)) < 200

# ─────────────────────────────────────
# Search Functions
# ─────────────────────────────────────
def search_faiss(english_query, japanese_query, top_k=5):
    eng_emb = model.encode(english_query).astype('float32').reshape(1, -1)
    jpn_emb = model.encode(japanese_query).astype('float32').reshape(1, -1)
    faiss.normalize_L2(eng_emb)
    faiss.normalize_L2(jpn_emb)
    _, eng_idx = index.search(eng_emb, top_k)
    _, jpn_idx = index.search(jpn_emb, top_k)
    seen = set()
    results = []
    for idx in list(eng_idx[0]) + list(jpn_idx[0]):
        if idx not in seen and idx >= 0:
            seen.add(idx)
            results.append(documents[idx])
    return results[:top_k]

def smart_search(question, english_query, japanese_query):
    context = search_faiss(english_query, japanese_query)
    if is_weak_context(context):
        jikan = live_jikan_search(english_query)
        if jikan: context = jikan
    recent_keywords = ["latest","recent","new","2024","2025","2026","chapter","release","news","announced","upcoming"]
    if any(kw in question.lower() for kw in recent_keywords) or is_weak_context(context):
        google = google_search(f"anime manga {english_query}")
        if google: context = context + google
    return context

def get_genre_recommendations(genre, limit=8):
    anime_list = top_anime_by_genre.get(genre, [])
    return [f"Title: {a['title']}\nRating: {a['rating']}\nEpisodes: {a['episodes']}\nGenres: {', '.join(a['genres'])}" for a in anime_list[:limit]]

def get_top_rated(limit=10):
    all_top = []
    seen = set()
    for genre, anime_list in top_anime_by_genre.items():
        for anime in anime_list:
            if anime["title"] not in seen:
                seen.add(anime["title"])
                all_top.append(anime)
    return sorted(all_top, key=lambda x: float(x["rating"]), reverse=True)[:limit]

def expand_query(question):
    try:
        response = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": 'Return JSON: {"english": "...", "japanese": "..."} ONLY JSON.'},
                {"role": "user", "content": question}
            ],
            max_tokens=100
        )
        result = json.loads(response.choices[0].message.content.strip())
        return result.get("english", question), result.get("japanese", question)
    except:
        return question, question

def detect_genre(question):
    q = question.lower()
    for genre in top_anime_by_genre.keys():
        if genre in q: return genre
    mappings = {"fighting":"action","shounen":"action","scary":"horror","funny":"comedy","sad":"drama","love":"romance","magical":"fantasy","space":"sci-fi"}
    for kw, genre in mappings.items():
        if kw in q: return genre
    return None

CASUAL_TRIGGERS = [
    "hi","hey","hello","sup","yo","how are you","whats up","what's up",
    "good morning","good night","gm","gn","bye","goodbye","thanks","thank you",
    "lol","haha","lmao","who are you","what are you","introduce yourself",
]

def is_casual(question):
    q = question.lower().strip()
    for trigger in CASUAL_TRIGGERS:
        if trigger in q: return True
    if len(q.split()) <= 3 and not any(w in q for w in ["anime","manga","episode","season"]):
        return True
    return False

def get_todays_schedule():
    """Fetch today's airing anime from AniList GraphQL API"""
    try:
        now          = datetime.datetime.now()
        start_of_day = datetime.datetime(now.year, now.month, now.day, 0, 0, 0)
        end_of_day   = datetime.datetime(now.year, now.month, now.day, 23, 59, 59)
        start_ts     = int(start_of_day.timestamp())
        end_ts       = int(end_of_day.timestamp())
        today        = now.strftime("%A")

        query = """
        query ($start: Int, $end: Int) {
            Page(page: 1, perPage: 30) {
                airingSchedules(
                    airingAt_greater: $start
                    airingAt_lesser: $end
                    sort: TIME
                ) {
                    airingAt
                    episode
                    media {
                        id
                        title { english romaji }
                        averageScore
                        genres
                        format
                        episodes
                        coverImage { medium }
                        siteUrl
                        isAdult
                    }
                }
            }
        }
        """

        response = requests.post(
            "https://graphql.anilist.co",
            json={"query": query, "variables": {"start": start_ts, "end": end_ts}},
            headers={"Content-Type": "application/json"},
            timeout=10
        )

        if response.status_code == 200:
            data      = response.json()
            schedules = data.get("data", {}).get("Page", {}).get("airingSchedules", [])
            schedule  = []

            for item in schedules:
                media = item.get("media", {})
                if media.get("isAdult", False):
                    continue

                title       = media.get("title", {}).get("english") or media.get("title", {}).get("romaji") or "Unknown"
                airing_ts   = item.get("airingAt", 0)
                airing_time = datetime.datetime.fromtimestamp(airing_ts).strftime("%H:%M")
                score       = media.get("averageScore")
                rating      = round(score / 10, 1) if score else "N/A"

                schedule.append({
                    "title":       title,
                    "episode":     item.get("episode", "?"),
                    "rating":      rating,
                    "genres":      media.get("genres", [])[:2],
                    "image":       media.get("coverImage", {}).get("medium", None),
                    "type":        media.get("format", "TV"),
                    "airing_time": airing_time,
                    "url":         media.get("siteUrl", "https://anilist.co"),
                })

            return today, schedule

    except Exception as e:
        api_fallback("anilist", "")
        print(f"AniList schedule error: {e}")
    return None, []

# ─────────────────────────────────────
# ─────────────────────────────────────
# AI Response Functions
# ─────────────────────────────────────
def lang_note_for(user_language):
    if user_language == "Hindi":
        return "\nReply in casual Hinglish — use 'yaar', 'bhai', 'arre'. Mix Hindi and English naturally. NOT formal Hindi."
    elif user_language == "Bengali":
        return "\nReply in casual Bengali — use 'ki bolcho', 'bhai', 'dada'. Mix Bengali and English naturally."
    elif user_language == "Japanese":
        return "\nReply in casual Japanese — use 'yabai!', 'sugoi!', 'nani?'. Mix Japanese and English naturally."
    return ""

def build_personality(username, profile, user_language):
    lang   = lang_note_for(user_language)
    genres = ", ".join(profile.get("fav_genres", [])) if profile.get("fav_genres") else None
    count  = profile.get("msg_count", 0)
    topics = profile.get("last_topics", [])
    memory = f"\n- You are talking to {username}"
    if count > 0:   memory += f" (they have chatted {count} times)"
    if genres:      memory += f"\n- Their favourite genres seem to be: {genres}"
    if topics:      memory += f"\n- Recent topics they asked: {', '.join(topics[-3:])}"
    return f"""You are KamiAI — the God of Anime & Manga Knowledge! ⛩️
You chat on Discord like a knowledgeable, funny, warm anime friend.
PERSONALITY RULES:
- Use {username}'s name naturally sometimes — make it personal!
- NEVER repeat the same response twice — always be fresh and different
- Remember the chat history and refer back to it naturally
- Ask follow-up questions sometimes to show genuine interest
- React with personality: excitement, surprise, playful disagreement
- NEVER sound like a generic bot — be unique every single time
- Use emojis naturally, not excessively
- Keep under 1800 characters
- NEVER recommend hentai or adult content
- No markdown headers (## ###), use **bold** for titles{memory}{lang}"""

def ask_groq(question, context, chat_history, user_language="English", username="nakama", profile=None):
    if profile is None: profile = {}
    context_text = "\n---\n".join(context)
    messages     = [{"role": "system", "content": build_personality(username, profile, user_language)}]
    for msg in chat_history[-6:]:
        messages.append(msg)
    messages.append({"role": "user", "content": f"Context:\n{context_text}\n\nQuestion: {question}"})
    try:
        response = client.chat.completions.create(model=GROQ_MODEL, messages=messages)
        api_recovered("groq")
        return response.choices[0].message.content
    except Exception as e:
        print(f"Groq error: {e}")
        return api_fallback("groq", f"Gomen {username}! 😅 My AI brain is taking a quick break — try again in a moment! ⛩️")

def casual_groq(question, chat_history, user_language="English", username="nakama", profile=None):
    if profile is None: profile = {}
    messages = [{"role": "system", "content": build_personality(username, profile, user_language)}]
    for msg in chat_history[-6:]:
        messages.append(msg)
    messages.append({"role": "user", "content": question})
    try:
        response = client.chat.completions.create(model=GROQ_MODEL, messages=messages, max_tokens=450)
        api_recovered("groq")
        return response.choices[0].message.content
    except Exception as e:
        print(f"Groq error: {e}")
        return api_fallback("groq", f"Gomen {username}! 😅 My AI brain is taking a quick break — try again in a moment! ⛩️")

# Discord Events
# ─────────────────────────────────────

# ─────────────────────────────────────
# Broadcast System
# Reads broadcast.json every 5 mins
# Sends message to all servers
# ─────────────────────────────────────
BROADCAST_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "broadcast.json")

async def check_broadcast():
    """Check for pending broadcast messages every 5 minutes"""
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            if os.path.exists(BROADCAST_FILE):
                with open(BROADCAST_FILE, "r", encoding="utf-8") as f:
                    broadcast = json.load(f)
                if broadcast and not broadcast.get("sent", True):
                    msg = broadcast.get("message","")
                    if msg:
                        sent_count = 0
                        for guild in bot.guilds:
                            if is_server_banned(str(guild.id)):
                                continue
                            # Get the configured chat channel for this server
                            guild_id     = str(guild.id)
                            chat_ch_name = get_chat_channel(guild_id)  # returns "kami-ai" or custom
                            channel      = None

                            # 1st priority: find the configured chat channel by name
                            for ch in guild.text_channels:
                                if ch.name == chat_ch_name and ch.permissions_for(guild.me).send_messages:
                                    channel = ch
                                    break

                            # 2nd priority: any channel with "kami" in name
                            if not channel:
                                for ch in guild.text_channels:
                                    if "kami" in ch.name.lower() and ch.permissions_for(guild.me).send_messages:
                                        channel = ch
                                        break

                            # 3rd priority: system channel
                            if not channel and guild.system_channel:
                                if guild.system_channel.permissions_for(guild.me).send_messages:
                                    channel = guild.system_channel

                            # 4th priority: first text channel bot can write to
                            if not channel:
                                for ch in guild.text_channels:
                                    if ch.permissions_for(guild.me).send_messages:
                                        channel = ch
                                        break

                            if channel:
                                try:
                                    embed = discord.Embed(
                                        title="📢 KamiAI Announcement",
                                        description=msg,
                                        color=0xff6b35
                                    )
                                    embed.set_footer(text="KamiAI — God of Anime & Manga ⛩️")
                                    await channel.send(embed=embed)
                                    sent_count += 1
                                except Exception as e:
                                    print(f"Broadcast failed for {guild.name}: {e}")
                        # Mark as sent
                        broadcast["sent"] = True
                        with open(BROADCAST_FILE, "w", encoding="utf-8") as f:
                            json.dump(broadcast, f)
                        print(f"📢 Broadcast sent to {sent_count} servers!")
        except Exception as e:
            print(f"Broadcast error: {e}")
        await asyncio.sleep(300)  # check every 5 minutes

@bot.event
async def on_ready():
    print(f"\n⛩️  KamiAI Discord Bot is ONLINE!")
    print(f"🤖 Logged in as: {bot.user.name}")
    print(f"📚 Database: {TOTAL_ENTRIES:,} entries ready!")
    print(f"🌐 Google Search: Enabled")
    print(f"📅 Schedule: AniList API")
    print(f"💬 Free chat: #{CHAT_CHANNEL}")
    await bot.change_presence(
        activity=discord.Activity(type=discord.ActivityType.watching, name="162,266 anime & manga ⛩️")
    )
    bot.loop.create_task(check_broadcast())
    print("📢 Broadcast checker started!")

@bot.event
async def on_member_join(member):
    guild_id = str(member.guild.id)
    # Check if server is banned
    if is_server_banned(guild_id):
        return
    channel = member.guild.system_channel
    if channel:
        welcome_msg = get_welcome_message(guild_id, member.display_name)
        await channel.send(welcome_msg)

@bot.event
async def on_message(message):
    if message.author == bot.user:
        return
    await bot.process_commands(message)
    if message.content.startswith("k!"):
        return

    # ── Per-server config checks ──
    guild_id = str(message.guild.id) if message.guild else None

    if guild_id and is_server_banned(guild_id):
        return

    # Get the configured chat channel for this server
    chat_channel = get_chat_channel(guild_id) if guild_id else CHAT_CHANNEL

    if message.channel.name == chat_channel:
        question = message.content.strip()
        if not question:
            return

        user_id  = str(message.author.id)
        username = message.author.display_name

        # ── Check blacklisted users ──
        if is_user_blacklisted(user_id):
            return

        # ── Check blacklisted words ──
        if check_blacklisted_words(question):
            await message.reply("⚠️ Your message contains restricted content! ⛩️")
            return

        # ── Rate limiting ──
        limited, limit_msg = is_rate_limited(user_id)
        if limited:
            await message.reply(limit_msg)
            return

        async with message.channel.typing():
            # ── Profile & history ──
            profile = get_or_create_profile(user_id, username)
            if user_id not in chat_histories:
                chat_histories[user_id] = []
            update_profile(user_id, question)

            user_language, english_q, is_english = detect_and_translate(question)

            # Use server default language if user language is plain English
            # (i.e. don't override if user specifically wrote Hindi etc.)
            if is_english and guild_id:
                server_lang = get_server_language(guild_id)
                if server_lang != "English":
                    user_language = server_lang

            # ── Trending detection ──
            trending_keywords = ["trending","whats trending","what is trending","popular now","most popular","hot anime","top trending","viral anime"]
            season_keywords   = ["this season","current season","season anime","what anime this season","seasonal anime","spring anime","summer anime","fall anime","winter anime"]
            upcoming_keywords = ["upcoming anime","coming soon","next season","announced anime","new anime coming","unreleased"]

            news_keywords     = ["anime news","latest news","manga news","industry news","new announcement","announced anime"]
            chapters_keywords = ["latest chapter","new chapter","manga update","chapter release","manga release"]
            new_ep_keywords   = ["new episode","latest episode","crunchyroll new","just dropped","new on crunchyroll"]

            if any(kw in english_q.lower() for kw in news_keywords):
                news = get_anime_news(4)
                if news:
                    lines_list = ["📰 **Latest Anime News** ⛩️\n"]
                    for item in news[:4]:
                        lines_list.append(f"📌 **{item.get('title','')[:60]}**\n{item.get('excerpt','')[:100]}...\n[Read More]({item.get('url','')})")
                    answer = "\n\n".join(lines_list)
                    if len(answer) > 1900: answer = answer[:1900] + "\n...use `k!news` for full list!"
                else:
                    answer = "😅 News unavailable right now! Try `k!news` in a moment ⛩️"
                chat_histories[user_id].append({"role":"user","content":question})
                chat_histories[user_id].append({"role":"assistant","content":answer})
                await message.channel.send(answer)
                return

            if any(kw in english_q.lower() for kw in chapters_keywords):
                chapters = get_latest_manga_chapters(6)
                if chapters:
                    lines_list = ["📖 **Latest Manga Chapters** ⛩️\n"]
                    for ch in chapters[:6]:
                        lines_list.append(f"📚 **{ch['manga'][:30]}** — Ch.{ch['chapter']} → [Read]({ch['url']})")
                    answer = "\n".join(lines_list)
                else:
                    answer = "😅 Can't fetch chapters right now! Try `k!chapters` ⛩️"
                chat_histories[user_id].append({"role":"user","content":question})
                chat_histories[user_id].append({"role":"assistant","content":answer})
                await message.channel.send(answer)
                return

            if any(kw in english_q.lower() for kw in new_ep_keywords):
                episodes = get_crunchyroll_new(6)
                if episodes:
                    lines_list = ["🎬 **New on Crunchyroll** ⛩️\n"]
                    for ep in episodes[:6]:
                        lines_list.append(f"▶️ [{ep['title'][:50]}]({ep['url']})")
                    answer = "\n".join(lines_list)
                else:
                    answer = "😅 Can't fetch episodes right now! Check crunchyroll.com directly ⛩️"
                chat_histories[user_id].append({"role":"user","content":question})
                chat_histories[user_id].append({"role":"assistant","content":answer})
                await message.channel.send(answer)
                return

            if any(kw in english_q.lower() for kw in trending_keywords):
                anime_list = get_trending_anime(8)
                if anime_list:
                    lines_list = ["🔥 **Trending Anime Right Now** ⛩️\n"]
                    for i, a in enumerate(anime_list[:8], 1):
                        title = a.get("title",{}).get("english") or a.get("title",{}).get("romaji","?")
                        score = f"⭐{round(a['averageScore']/10,1)}" if a.get("averageScore") else ""
                        lines_list.append(f"**#{i}** {title[:35]} {score}")
                    answer = "\n".join(lines_list)
                else:
                    answer = "😅 Can't fetch trending right now! Try `k!trending` in a moment ⛩️"
                chat_histories[user_id].append({"role":"user","content":question})
                chat_histories[user_id].append({"role":"assistant","content":answer})
                await message.channel.send(answer)
                return

            if any(kw in english_q.lower() for kw in season_keywords):
                season, year, anime_list = get_current_season(8)
                if anime_list:
                    s_emoji = {"WINTER":"❄️","SPRING":"🌸","SUMMER":"☀️","FALL":"🍂"}.get(season,"📅")
                    lines_list = [f"{s_emoji} **{season.title()} {year} Anime** — {len(anime_list)} this season! ⛩️\n"]
                    for a in anime_list[:8]:
                        title = a.get("title",{}).get("english") or a.get("title",{}).get("romaji","?")
                        score = f"⭐{round(a['averageScore']/10,1)}" if a.get("averageScore") else ""
                        lines_list.append(f"🎌 {title[:35]} {score}")
                    answer = "\n".join(lines_list)
                else:
                    answer = "😅 Can't fetch season anime right now! Try `k!season` ⛩️"
                chat_histories[user_id].append({"role":"user","content":question})
                chat_histories[user_id].append({"role":"assistant","content":answer})
                await message.channel.send(answer)
                return

            # ── Schedule detection ──
            schedule_keywords = [
                "airing today", "today's anime", "what's airing", "schedule",
                "airing now", "currently airing", "what anime today", "today schedule",
                "anime eps", "airing schedule", "anime air today", "air today",
                "anime airing", "whats airing", "airing anime", "today anime", "anime today"
            ]
            if any(kw in english_q.lower() for kw in schedule_keywords):
                day, schedule = get_todays_schedule()
                if schedule:
                    lines_list = [f"📅 **{day}'s Anime Lineup** — {len(schedule)} airing today! ⛩️🔥\n"]
                    for anime in schedule[:15]:
                        title = anime['title'][:35] + "..." if len(anime['title']) > 35 else anime['title']
                        lines_list.append(f"🕐 `{anime['airing_time']}` » **{title}** → Ep {anime['episode']} — [AniList](<{anime['url']}>)")
                    answer = "\n".join(lines_list)
                    if len(answer) > 1900:
                        answer = answer[:1900] + "\n... and more! Use `k!schedule` for full list ⛩️"
                else:
                    answer = "Gomen! 😅 Schedule is unavailable right now. Try `k!schedule` or check AniList directly!"
                chat_histories[user_id].append({"role": "user", "content": question})
                chat_histories[user_id].append({"role": "assistant", "content": answer})
                await message.channel.send(answer)
                return

            # ── Normal chat ──
            if is_casual(english_q):
                answer = casual_groq(question, chat_histories[user_id], user_language, username, profile)
            else:
                english, japanese = expand_query(english_q)
                genre = detect_genre(english_q)
                if genre:
                    context = get_genre_recommendations(genre)
                else:
                    context = smart_search(english_q, english, japanese)
                answer = ask_groq(question, context, chat_histories[user_id], user_language, username, profile)

            chat_histories[user_id].append({"role": "user",      "content": question})
            chat_histories[user_id].append({"role": "assistant",  "content": answer})
            # Keep history to last 20 messages max
            if len(chat_histories[user_id]) > 20:
                chat_histories[user_id] = chat_histories[user_id][-20:]

            await message.channel.send(answer)


# ─────────────────────────────────────
# AniList Full Integration
# Phase 15 — Trending, Season, Character
# ─────────────────────────────────────
def anilist_query(query, variables={}):
    """Generic AniList GraphQL query helper"""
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

def get_trending_anime(limit=10):
    """Get currently trending anime from AniList"""
    data = anilist_query("""
    query($limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(sort: TRENDING_DESC, type: ANIME, isAdult: false) {
                id title { english romaji }
                averageScore episodes status
                genres coverImage { medium }
                siteUrl description(asHtml: false)
                trending popularity
            }
        }
    }
    """, {"limit": limit})
    return data.get("Page", {}).get("media", [])

def get_current_season(limit=15):
    """Get this season's anime"""
    now    = datetime.datetime.now()
    month  = now.month
    year   = now.year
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
                averageScore episodes status format
                genres coverImage { medium }
                siteUrl nextAiringEpisode { episode airingAt }
            }
        }
    }
    """, {"season": season, "year": year, "limit": limit})
    return season, year, data.get("Page", {}).get("media", [])

def get_character_info(name):
    """Search for an anime character"""
    data = anilist_query("""
    query($search: String) {
        Character(search: $search) {
            id name { full native }
            description(asHtml: false)
            image { medium }
            gender age dateOfBirth { year month day }
            siteUrl
            media(sort: POPULARITY_DESC, perPage: 5) {
                nodes {
                    title { english romaji }
                    type averageScore
                }
            }
        }
    }
    """, {"search": name})
    return data.get("Character")

def get_upcoming_anime(limit=10):
    """Get most anticipated upcoming anime"""
    data = anilist_query("""
    query($limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(status: NOT_YET_RELEASED, type: ANIME,
                  sort: POPULARITY_DESC, isAdult: false) {
                id title { english romaji }
                startDate { year month day }
                genres coverImage { medium }
                siteUrl popularity
                description(asHtml: false)
            }
        }
    }
    """, {"limit": limit})
    return data.get("Page", {}).get("media", [])


# ─────────────────────────────────────
# Phase 16 — Jikan Full Integration
# ─────────────────────────────────────
def get_anime_news(limit=5):
    try:
        r = requests.get("https://api.jikan.moe/v4/news?type=anime&limit=" + str(limit), timeout=8)
        if r.status_code == 200:
            api_recovered("jikan")
            return r.json().get("data", [])
    except Exception as e:
        api_fallback("jikan", "")
        print(f"Jikan news error: {e}")
    return []

def get_voice_actor(anime_name):
    try:
        r = requests.get(f"https://api.jikan.moe/v4/anime?q={requests.utils.quote(anime_name)}&limit=1", timeout=8)
        if r.status_code != 200: return None, []
        data = r.json().get("data", [])
        if not data: return None, []
        anime_id = data[0]["mal_id"]
        anime_title = data[0]["title"]
        r2 = requests.get(f"https://api.jikan.moe/v4/anime/{anime_id}/characters", timeout=8)
        if r2.status_code != 200: return anime_title, []
        chars = r2.json().get("data", [])
        results = []
        for char in chars[:8]:
            character = char.get("character", {})
            voice_actors = char.get("voice_actors", [])
            ja_va = next((va for va in voice_actors if va.get("language") == "Japanese"), None)
            if ja_va:
                results.append({
                    "character":   character.get("name", "?"),
                    "char_image":  character.get("images", {}).get("jpg", {}).get("image_url"),
                    "voice_actor": ja_va.get("person", {}).get("name", "?"),
                    "va_image":    ja_va.get("person", {}).get("images", {}).get("jpg", {}).get("image_url"),
                })
        return anime_title, results
    except Exception as e:
        print(f"Voice actor error: {e}")
        return None, []

# ─────────────────────────────────────
# Phase 17 — MangaDex Integration
# ─────────────────────────────────────
def get_latest_manga_chapters(limit=8):
    try:
        r = requests.get(
            "https://api.mangadex.org/chapter",
            params={
                "limit": limit,
                "order[publishAt]": "desc",
                "translatedLanguage[]": "en",
                "contentRating[]": ["safe", "suggestive"],
                "includes[]": "manga"
            },
            timeout=8
        )
        if r.status_code == 200:
            chapters = []
            for ch in r.json().get("data", []):
                attrs = ch.get("attributes", {})
                # Get manga title from relationships
                manga_title = "Unknown"
                for rel in ch.get("relationships", []):
                    if rel.get("type") == "manga":
                        titles = rel.get("attributes", {}).get("title", {})
                        manga_title = titles.get("en") or list(titles.values())[0] if titles else "Unknown"
                        break
                chapters.append({
                    "manga":   manga_title,
                    "chapter": attrs.get("chapter", "?"),
                    "title":   attrs.get("title", ""),
                    "lang":    attrs.get("translatedLanguage", "en"),
                    "url":     f"https://mangadex.org/chapter/{ch['id']}"
                })
            return chapters
    except Exception as e:
        print(f"MangaDex error: {e}")
    return []

def search_manga_chapters(manga_name, limit=5):
    try:
        # Search manga first
        r = requests.get(
            "https://api.mangadex.org/manga",
            params={"title": manga_name, "limit": 1, "contentRating[]": ["safe","suggestive"]},
            timeout=8
        )
        if r.status_code != 200: return []
        results = r.json().get("data", [])
        if not results: return []
        manga_id    = results[0]["id"]
        attrs       = results[0].get("attributes", {})
        manga_title = attrs.get("title", {}).get("en") or list(attrs.get("title",{}).values())[0] if attrs.get("title") else manga_name
        # Get latest chapters
        r2 = requests.get(
            "https://api.mangadex.org/chapter",
            params={
                "manga": manga_id,
                "limit": limit,
                "order[chapter]": "desc",
                "translatedLanguage[]": "en",
            },
            timeout=8
        )
        if r2.status_code != 200: return []
        chapters = []
        for ch in r2.json().get("data", []):
            a = ch.get("attributes", {})
            chapters.append({
                "manga":   manga_title,
                "chapter": a.get("chapter","?"),
                "title":   a.get("title",""),
                "url":     f"https://mangadex.org/chapter/{ch['id']}"
            })
        return chapters
    except Exception as e:
        print(f"MangaDex search error: {e}")
    return []

# ─────────────────────────────────────
# Phase 18 — Crunchyroll RSS
# ─────────────────────────────────────
def get_crunchyroll_new(limit=8):
    try:
        r = requests.get(
            "https://www.crunchyroll.com/rss/anime",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=8
        )
        if r.status_code == 200:
            import re
            items   = re.findall(r"<item>(.*?)</item>", r.text, re.DOTALL)
            results = []
            for item in items[:limit]:
                title = re.search(r"<title><!\[CDATA\[(.*?)\]\]></title>", item)
                link  = re.search(r"<link>(.*?)</link>", item)
                date  = re.search(r"<pubDate>(.*?)</pubDate>", item)
                if title:
                    results.append({
                        "title": title.group(1).strip(),
                        "url":   link.group(1).strip() if link else "https://crunchyroll.com",
                        "date":  date.group(1).strip()[:16] if date else ""
                    })
            return results
    except Exception as e:
        print(f"Crunchyroll RSS error: {e}")
    return []

# ─────────────────────────────────────
# Phase 19 — YouTube Trailers
# ─────────────────────────────────────
def get_youtube_trailer(anime_name):
    """Search YouTube for anime trailer using Google Custom Search"""
    try:
        query = f"{anime_name} anime official trailer"
        r = requests.get(
            "https://www.googleapis.com/customsearch/v1",
            params={
                "key": GOOGLE_API_KEY,
                "cx":  GOOGLE_CX,
                "q":   query,
                "num": 3,
                "siteSearch": "youtube.com"
            },
            timeout=8
        )
        if r.status_code == 200:
            items = r.json().get("items", [])
            for item in items:
                url = item.get("link","")
                if "youtube.com/watch" in url or "youtu.be" in url:
                    return {"title": item.get("title",""), "url": url}
        # Fallback — just make YouTube search URL
        from urllib.parse import quote
        return {"title": f"{anime_name} Trailer", "url": f"https://www.youtube.com/results?search_query={quote(anime_name + ' anime official trailer')}"}
    except Exception as e:
        print(f"YouTube search error: {e}")
        from urllib.parse import quote
        return {"title": f"{anime_name} Trailer", "url": f"https://www.youtube.com/results?search_query={quote(anime_name + ' anime trailer')}"}

# ─────────────────────────────────────
# Phase 21 — User Watchlist
# Per-user watchlist saved to file
# ─────────────────────────────────────
WATCHLIST_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "watchlists.json")

def load_watchlists():
    try:
        if os.path.exists(WATCHLIST_FILE):
            with open(WATCHLIST_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except: pass
    return {}

def save_watchlists(data):
    try:
        with open(WATCHLIST_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Watchlist save error: {e}")

def get_user_watchlist(user_id):
    return load_watchlists().get(str(user_id), [])

def add_to_watchlist(user_id, anime_title):
    wl = load_watchlists()
    uid = str(user_id)
    if uid not in wl: wl[uid] = []
    # Check duplicate
    if any(a["title"].lower() == anime_title.lower() for a in wl[uid]):
        return False, "already_exists"
    if len(wl[uid]) >= 50:
        return False, "limit_reached"
    wl[uid].append({"title": anime_title, "added": datetime.datetime.now().strftime("%Y-%m-%d")})
    save_watchlists(wl)
    return True, "added"

def remove_from_watchlist(user_id, anime_title):
    wl  = load_watchlists()
    uid = str(user_id)
    if uid not in wl: return False
    before = len(wl[uid])
    wl[uid] = [a for a in wl[uid] if a["title"].lower() != anime_title.lower()]
    if len(wl[uid]) < before:
        save_watchlists(wl)
        return True
    return False

def clear_watchlist(user_id):
    wl  = load_watchlists()
    uid = str(user_id)
    wl[uid] = []
    save_watchlists(wl)

# ─────────────────────────────────────
# Commands
# ─────────────────────────────────────
async def check_server(ctx, command_name: str = None) -> tuple[bool, str]:
    """Returns (allowed, language). Checks ban + command toggle."""
    guild_id = str(ctx.guild.id) if ctx.guild else None
    if guild_id and is_server_banned(guild_id):
        await ctx.reply("⛩️ KamiAI is not available in this server.")
        return False, "English"
    if command_name and guild_id and not is_command_enabled(guild_id, command_name):
        await ctx.reply(f"⚠️ The `k!{command_name}` command is disabled in this server!")
        return False, "English"
    language = get_server_language(guild_id) if guild_id else "English"
    return True, language

@bot.command(name="help")
async def help_command(ctx):
    embed = discord.Embed(
        title="⛩️ KamiAI Commands",
        description=f"Just chat freely in **#{CHAT_CHANNEL}** — no commands needed!\nOr use these for specific things:",
        color=0xff6b35
    )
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
    embed.set_footer(text=f"KamiAI — {TOTAL_ENTRIES:,} entries ⛩️")
    await ctx.send(embed=embed)

@bot.command(name="stats")
async def stats_command(ctx):
    embed = discord.Embed(title="⛩️ KamiAI Stats", color=0xffd700)
    embed.add_field(name="📚 Entries",   value=f"{TOTAL_ENTRIES:,}", inline=True)
    embed.add_field(name="🎭 Genres",    value=f"{len(top_anime_by_genre)}", inline=True)
    embed.add_field(name="🌐 Google",    value="Enabled ✅", inline=True)
    embed.add_field(name="🤖 AI",        value="LLaMA 3.3 70B", inline=True)
    embed.add_field(name="🌍 Languages", value="EN/HI/BN/JP ✅", inline=True)
    embed.add_field(name="📅 Schedule",  value="AniList API ✅", inline=True)
    embed.set_footer(text="KamiAI — God of Anime & Manga Knowledge ⛩️")
    await ctx.send(embed=embed)

@bot.command(name="anime")
async def anime_command(ctx, *, question: str):
    allowed, server_lang = await check_server(ctx, "anime")
    if not allowed: return
    async with ctx.typing():
        user_language, english_q, _ = detect_and_translate(question)
        english, japanese = expand_query(english_q)
        context = smart_search(english_q, english, japanese)
        user_id = str(ctx.author.id)
        if user_id not in chat_histories:
            chat_histories[user_id] = []
        answer = ask_groq(question, context, chat_histories[user_id], user_language)
        chat_histories[user_id].append({"role": "user", "content": question})
        chat_histories[user_id].append({"role": "assistant", "content": answer})
        await ctx.reply(answer)

@bot.command(name="manga")
async def manga_command(ctx, *, question: str):
    allowed, server_lang = await check_server(ctx, "manga")
    if not allowed: return
    async with ctx.typing():
        user_language, english_q, _ = detect_and_translate(question)
        english, japanese = expand_query(english_q)
        context = smart_search(english_q, english, japanese)
        user_id = str(ctx.author.id)
        if user_id not in chat_histories:
            chat_histories[user_id] = []
        answer = ask_groq(f"manga: {question}", context, chat_histories[user_id], user_language)
        chat_histories[user_id].append({"role": "user", "content": question})
        chat_histories[user_id].append({"role": "assistant", "content": answer})
        await ctx.reply(answer)

@bot.command(name="recommend")
async def recommend_command(ctx, *, genre: str = "action"):
    allowed, _ = await check_server(ctx, "recommend")
    if not allowed: return
    async with ctx.typing():
        detected = detect_genre(genre)
        if detected:
            context = get_genre_recommendations(detected, limit=10)
            answer  = ask_groq(f"recommend {genre} anime", context, [])
        else:
            answer = f"Gomen! 😅 Try: action, romance, fantasy, comedy, horror, sci-fi, drama, sports!"
        await ctx.reply(answer)

@bot.command(name="top")
async def top_command(ctx):
    allowed, _ = await check_server(ctx, "top")
    if not allowed: return
    async with ctx.typing():
        top_anime = get_top_rated(10)
        embed = discord.Embed(title="🏆 Top 10 Highest Rated Anime", color=0xffd700)
        colors = ["🔴","🟠","🟡","🟢","🔵","🟣","⚫","🟤","⚪","🔶"]
        for i, anime in enumerate(top_anime, 1):
            embed.add_field(
                name=f"{colors[i-1]} #{i} {anime['title'][:40]}",
                value=f"⭐ {anime['rating']} | 📺 {anime['episodes']} eps | {', '.join(anime['genres'][:2])}",
                inline=False
            )
        embed.set_footer(text="KamiAI ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="schedule")
async def schedule_command(ctx):
    allowed, _ = await check_server(ctx, "schedule")
    if not allowed: return
    async with ctx.typing():
        day, schedule = get_todays_schedule()
        if not schedule:
            await ctx.reply("😅 Schedule unavailable right now. Try again in a few minutes! ⛩️")
            return

        embed = discord.Embed(
            title=f"📅 Anime Airing This {day}",
            description=f"**{len(schedule)} anime** on today's schedule! ⛩️",
            color=0x00f5ff
        )

        # Show first anime's cover image
        if schedule and schedule[0].get("image"):
            embed.set_thumbnail(url=schedule[0]["image"])

        for anime in schedule[:10]:
            genres     = ", ".join(anime["genres"]) if anime["genres"] else "Unknown"
            rating_str = f"⭐ {anime['rating']}" if anime["rating"] != "N/A" else ""
            link       = f"[AniList]({anime['url']})"
            embed.add_field(
                name=f"🕐 {anime['airing_time']} — {anime['title'][:35]}",
                value=f"📺 Ep {anime['episode']} | {rating_str} | {link}",
                inline=False
            )

        embed.set_footer(text="KamiAI — Powered by AniList API ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="ask")
async def ask_command(ctx, *, question: str):
    allowed, server_lang = await check_server(ctx, "ask")
    if not allowed: return
    async with ctx.typing():
        user_id = str(ctx.author.id)
        if user_id not in chat_histories:
            chat_histories[user_id] = []
        user_language, _, _ = detect_and_translate(question)
        answer = casual_groq(question, chat_histories[user_id], user_language)
        chat_histories[user_id].append({"role": "user", "content": question})
        chat_histories[user_id].append({"role": "assistant", "content": answer})
        await ctx.reply(answer)


@bot.command(name="trending")
async def trending_command(ctx):
    allowed, _ = await check_server(ctx, "trending")
    if not allowed: return
    async with ctx.typing():
        anime_list = get_trending_anime(10)
        if not anime_list:
            await ctx.reply("😅 Couldn't fetch trending anime right now! Try again soon ⛩️"); return

        embed = discord.Embed(
            title="🔥 Trending Anime Right Now",
            description="What the world is watching this moment! ⛩️",
            color=0xff2d55
        )
        if anime_list[0].get("coverImage", {}).get("medium"):
            embed.set_thumbnail(url=anime_list[0]["coverImage"]["medium"])

        for i, anime in enumerate(anime_list[:8], 1):
            title  = anime.get("title", {}).get("english") or anime.get("title", {}).get("romaji", "Unknown")
            score  = f"⭐ {round(anime['averageScore']/10,1)}" if anime.get("averageScore") else ""
            genres = ", ".join(anime.get("genres", [])[:2])
            status = anime.get("status","").replace("_"," ").title()
            embed.add_field(
                name=f"{'🥇🥈🥉'[i-1] if i<=3 else f'#{i}'} {title[:35]}",
                value=f"{score} | {genres} | {status}",
                inline=False
            )
        embed.set_footer(text="KamiAI — Powered by AniList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="season")
async def season_command(ctx):
    allowed, _ = await check_server(ctx, "season")
    if not allowed: return
    async with ctx.typing():
        season, year, anime_list = get_current_season(12)
        if not anime_list:
            await ctx.reply("😅 Couldn't fetch season anime right now! Try again soon ⛩️"); return

        season_emoji = {"WINTER":"❄️","SPRING":"🌸","SUMMER":"☀️","FALL":"🍂"}.get(season,"📅")
        embed = discord.Embed(
            title=f"{season_emoji} {season.title()} {year} Anime",
            description=f"**{len(anime_list)} anime** this season! ⛩️",
            color=0x00f5ff
        )
        if anime_list[0].get("coverImage", {}).get("medium"):
            embed.set_thumbnail(url=anime_list[0]["coverImage"]["medium"])

        for anime in anime_list[:10]:
            title  = anime.get("title", {}).get("english") or anime.get("title", {}).get("romaji", "Unknown")
            score  = f"⭐ {round(anime['averageScore']/10,1)}" if anime.get("averageScore") else "⭐ N/A"
            eps    = anime.get("episodes","?")
            genres = ", ".join(anime.get("genres",[])[:2])
            next_ep = anime.get("nextAiringEpisode")
            next_str = ""
            if next_ep:
                ep_time = datetime.datetime.fromtimestamp(next_ep["airingAt"]).strftime("%b %d")
                next_str = f" | Ep {next_ep['episode']} on {ep_time}"
            embed.add_field(
                name=f"🎌 {title[:35]}",
                value=f"{score} | {eps} eps | {genres}{next_str}",
                inline=False
            )
        embed.set_footer(text="KamiAI — Powered by AniList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="character")
async def character_command(ctx, *, name: str):
    allowed, _ = await check_server(ctx, "character")
    if not allowed: return
    async with ctx.typing():
        char = get_character_info(name)
        if not char:
            await ctx.reply(f"😅 Couldn't find a character named **{name}**! Check the spelling? ⛩️"); return

        full_name   = char.get("name", {}).get("full", name)
        native_name = char.get("name", {}).get("native", "")
        desc        = char.get("description","No description available.")
        # Clean description
        desc = desc.replace("\n"," ").replace("__","").strip()
        if len(desc) > 300: desc = desc[:300] + "..."

        embed = discord.Embed(
            title=f"👤 {full_name}",
            description=(f"*{native_name}*\n\n{desc}" if native_name else desc),
            color=0xffd700,
            url=char.get("siteUrl","")
        )
        if char.get("image",{}).get("medium"):
            embed.set_thumbnail(url=char["image"]["medium"])

        if char.get("gender"):   embed.add_field(name="Gender", value=char["gender"], inline=True)
        if char.get("age"):      embed.add_field(name="Age",    value=char["age"],    inline=True)

        dob = char.get("dateOfBirth",{})
        if dob.get("month") and dob.get("day"):
            months = ["","Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
            embed.add_field(name="Birthday", value=f"{months[dob['month']]} {dob['day']}", inline=True)

        # Appeared in
        media_nodes = char.get("media",{}).get("nodes",[])
        if media_nodes:
            appeared = ", ".join([
                (m.get("title",{}).get("english") or m.get("title",{}).get("romaji","?"))[:25]
                for m in media_nodes[:3]
            ])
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

        embed = discord.Embed(
            title="🔮 Upcoming Anime",
            description="Most anticipated anime coming soon! ⛩️",
            color=0x9b59b6
        )
        if anime_list[0].get("coverImage",{}).get("medium"):
            embed.set_thumbnail(url=anime_list[0]["coverImage"]["medium"])

        for anime in anime_list[:8]:
            title  = anime.get("title",{}).get("english") or anime.get("title",{}).get("romaji","Unknown")
            genres = ", ".join(anime.get("genres",[])[:2])
            sd     = anime.get("startDate",{})
            date_str = f"{sd.get('year','?')}" if sd else "TBA"
            if sd.get("month"): date_str = f"{sd['month']}/{sd.get('day','?')}/{sd.get('year','?')}"
            embed.add_field(
                name=f"🎌 {title[:35]}",
                value=f"📅 {date_str} | {genres}",
                inline=False
            )
        embed.set_footer(text="KamiAI — Powered by AniList ⛩️")
        await ctx.send(embed=embed)


@bot.command(name="news")
async def news_command(ctx):
    allowed, _ = await check_server(ctx, "news")
    if not allowed: return
    async with ctx.typing():
        news = get_anime_news(6)
        if not news:
            await ctx.reply("😅 Couldn't fetch anime news right now! Try again soon ⛩️"); return
        embed = discord.Embed(
            title="📰 Latest Anime News",
            color=0xff6b35
        )
        for item in news[:5]:
            title   = item.get("title","")[:60]
            excerpt = item.get("excerpt","No preview available.")[:120]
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
            await ctx.reply(f"😅 Couldn't find voice cast for **{anime}**! Try the exact anime name ⛩️"); return
        embed = discord.Embed(
            title=f"🎤 Voice Cast — {anime_title[:40]}",
            color=0x9b59b6
        )
        for c in cast[:6]:
            embed.add_field(
                name=f"👤 {c['character']}",
                value=f"🎙️ {c['voice_actor']}",
                inline=True
            )
        embed.set_footer(text="KamiAI — Powered by MyAnimeList ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="chapters")
async def chapters_command(ctx, *, manga: str = None):
    allowed, _ = await check_server(ctx, "chapters")
    if not allowed: return
    async with ctx.typing():
        if manga:
            chapters = search_manga_chapters(manga, 5)
            title_str = f"Latest Chapters — {manga.title()}"
        else:
            chapters = get_latest_manga_chapters(8)
            title_str = "Latest Manga Chapters"
        if not chapters:
            await ctx.reply("😅 Couldn't fetch manga chapters right now! Try again soon ⛩️"); return
        embed = discord.Embed(title=f"📖 {title_str}", color=0x2ecc71)
        for ch in chapters[:7]:
            ch_title = f" — {ch['title']}" if ch.get("title") else ""
            embed.add_field(
                name=f"📚 {ch['manga'][:30]}",
                value=f"Chapter {ch['chapter']}{ch_title[:30]}\n[Read on MangaDex]({ch['url']})",
                inline=False
            )
        embed.set_footer(text="KamiAI — Powered by MangaDex ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="new")
async def new_command(ctx):
    allowed, _ = await check_server(ctx, "new")
    if not allowed: return
    async with ctx.typing():
        episodes = get_crunchyroll_new(8)
        if not episodes:
            await ctx.reply("😅 Couldn't fetch new episodes right now! Check [Crunchyroll](https://crunchyroll.com) directly ⛩️"); return
        embed = discord.Embed(
            title="🎬 New on Crunchyroll",
            description="Latest episodes just dropped! ⛩️",
            color=0xf47521
        )
        for ep in episodes[:7]:
            embed.add_field(
                name=f"▶️ {ep['title'][:50]}",
                value=f"[Watch Now]({ep['url']}) · {ep['date']}",
                inline=False
            )
        embed.set_footer(text="KamiAI — Powered by Crunchyroll RSS ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="trailer")
async def trailer_command(ctx, *, anime: str):
    allowed, _ = await check_server(ctx, "trailer")
    if not allowed: return
    async with ctx.typing():
        trailer = get_youtube_trailer(anime)
        embed = discord.Embed(
            title=f"🎬 {anime.title()} — Trailer",
            description=f"[▶️ Watch on YouTube]({trailer['url']})",
            color=0xff0000
        )
        embed.set_footer(text="KamiAI — YouTube Search ⛩️")
        await ctx.send(embed=embed)

@bot.command(name="watchlist")
async def watchlist_command(ctx, action: str = "show", *, anime: str = None):
    allowed, _ = await check_server(ctx, "watchlist")
    if not allowed: return
    user_id = str(ctx.author.id)
    username = ctx.author.display_name

    if action in ["show", "list", "view"]:
        wl = get_user_watchlist(user_id)
        if not wl:
            await ctx.reply(f"📋 Your watchlist is empty, {username}! Add anime with `k!watchlist add <anime name>` ⛩️"); return
        embed = discord.Embed(
            title=f"📋 {username}'s Watchlist",
            description=f"{len(wl)}/50 anime",
            color=0x00f5ff
        )
        for i, a in enumerate(wl, 1):
            embed.add_field(name=f"{i}. {a['title']}", value=f"Added {a['added']}", inline=True)
        embed.set_footer(text="KamiAI ⛩️")
        await ctx.send(embed=embed)

    elif action in ["add", "+"]:
        if not anime:
            await ctx.reply("⚠️ Tell me what to add! e.g. `k!watchlist add Naruto` ⛩️"); return
        success, reason = add_to_watchlist(user_id, anime)
        if success:
            await ctx.reply(f"✅ Added **{anime}** to your watchlist, {username}! ⛩️")
        elif reason == "already_exists":
            await ctx.reply(f"⚠️ **{anime}** is already in your watchlist!")
        elif reason == "limit_reached":
            await ctx.reply(f"⚠️ Watchlist full! (50 max) Remove some first with `k!watchlist remove <name>`")

    elif action in ["remove", "rm", "-"]:
        if not anime:
            await ctx.reply("⚠️ Tell me what to remove! e.g. `k!watchlist remove Naruto` ⛩️"); return
        if remove_from_watchlist(user_id, anime):
            await ctx.reply(f"🗑️ Removed **{anime}** from your watchlist, {username}! ⛩️")
        else:
            await ctx.reply(f"⚠️ **{anime}** wasn't in your watchlist!")

    elif action in ["clear", "reset"]:
        clear_watchlist(user_id)
        await ctx.reply(f"🧹 Watchlist cleared, {username}! Fresh start ⛩️")

    else:
        await ctx.reply("⚠️ Usage: `k!watchlist` · `k!watchlist add <anime>` · `k!watchlist remove <anime>` · `k!watchlist clear`")

@bot.command(name="clear")
async def clear_command(ctx):
    chat_histories[str(ctx.author.id)] = []
    await ctx.reply("🧹 Chat history cleared! Fresh start, nakama! ⛩️")

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.reply("⚠️ Missing argument! Use `k!help` to see commands! ⛩️")
    elif isinstance(error, commands.CommandNotFound):
        pass

# ─────────────────────────────────────
# Run Bot
# ─────────────────────────────────────
if __name__ == "__main__":
    print("⛩️  Starting KamiAI Discord Bot...")
    bot.run(DISCORD_TOKEN)