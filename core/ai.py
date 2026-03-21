"""
⛩️ KamiAI — Shared AI core
Imported by both web_app.py and discord_bot.py.

Fixes applied:
  - is_likely_english() fast pre-check avoids LLM call for ~90% of messages
  - ask_groq_async() / casual_response_async() for use in FastAPI (non-blocking)
  - sanitize_broadcast() strips @everyone / @here from admin-sent messages
"""
import json
import time
import asyncio
from groq import Groq
from config import GROQ_MODEL, GROQ_API_KEY

client = Groq(api_key=GROQ_API_KEY)

# ── Simple TTL cache ──────────────────────────────────────────────────────────
_cache: dict = {}

def cache_get(key: str, ttl: int = 300):
    if key in _cache:
        value, ts = _cache[key]
        if time.time() - ts < ttl:
            return value
        del _cache[key]
    return None

def cache_set(key: str, value):
    _cache[key] = (value, time.time())

def cache_clear():
    _cache.clear()


# ── Fast English pre-check ────────────────────────────────────────────────────
def is_likely_english(text: str) -> bool:
    """
    Returns True if the text is very likely English, avoiding an LLM API call.
    Uses ASCII ratio: if >80% of characters are ASCII, treat as English.
    Handles edge cases: empty string, very short strings.
    """
    if not text:
        return True
    if len(text) <= 3:
        return True
    ascii_count = sum(1 for c in text if ord(c) < 128)
    return (ascii_count / len(text)) > 0.80


# ── Language detection ────────────────────────────────────────────────────────
SUPPORTED_LANGUAGES = {"English", "Hindi", "Bengali", "Japanese"}

def detect_and_translate(text: str) -> tuple[str, str, bool]:
    """
    Detect language and translate to English if needed.
    Skips the LLM call entirely for likely-English text.
    """
    # Fast path — skip API call for English text
    if is_likely_english(text):
        return "English", text, True

    try:
        r = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Detect the language of the user message. "
                        "Supported languages: English, Hindi, Bengali, Japanese. "
                        "If unsupported, treat as English. "
                        'Return ONLY valid JSON: {"language":"English","english":"<translated text>","is_english":true}'
                    ),
                },
                {"role": "user", "content": text},
            ],
            max_tokens=200,
        )
        result = json.loads(r.choices[0].message.content.strip())
        lang = result.get("language", "English")
        if lang not in SUPPORTED_LANGUAGES:
            lang = "English"
        english = result.get("english", text)
        return lang, english, lang == "English"
    except Exception:
        return "English", text, True


# ── Casual detection ──────────────────────────────────────────────────────────
CASUAL_TRIGGERS = {
    "hi", "hey", "hello", "howdy", "sup", "yo",
    "how are you", "how r u", "whats up", "what's up",
    "good morning", "good night", "gm", "gn",
    "bye", "goodbye", "cya", "see you", "sayonara",
    "thanks", "thank you", "arigatou", "thx", "ty",
    "lol", "haha", "lmao", "hehe", "xd",
    "nice", "cool", "awesome", "great", "wow",
    "i'm bored", "im bored", "bored",
    "who are you", "what are you", "introduce yourself",
}

ANIME_KEYWORDS = {"anime", "manga", "episode", "season", "chapter", "ova", "movie"}

def is_casual(question: str) -> bool:
    q = question.lower().strip()
    if any(trigger in q for trigger in CASUAL_TRIGGERS):
        return True
    if len(q.split()) <= 3 and not any(kw in q for kw in ANIME_KEYWORDS):
        return True
    return False


# ── Genre detection ───────────────────────────────────────────────────────────
GENRE_MAP = {
    "fighting": "Action",
    "shounen": "Action",
    "shonen": "Action",
    "scary": "Horror",
    "funny": "Comedy",
    "sad": "Drama",
    "emotional": "Drama",
    "love": "Romance",
    "magical": "Fantasy",
    "space": "Sci-Fi",
    "mecha": "Mecha",
    "school": "Slice of Life",
    "cooking": "Slice of Life",
    "sport": "Sports",
}

ALL_GENRES = [
    "Action", "Adventure", "Comedy", "Drama", "Fantasy", "Horror",
    "Mystery", "Romance", "Sci-Fi", "Slice of Life", "Sports",
    "Supernatural", "Thriller", "Mecha", "Psychological",
]

def detect_genre(question: str) -> str | None:
    q = question.lower()
    for genre in ALL_GENRES:
        if genre.lower() in q:
            return genre
    for keyword, genre in GENRE_MAP.items():
        if keyword in q:
            return genre
    return None


# ── Sanitization ──────────────────────────────────────────────────────────────
def sanitize_broadcast(text: str) -> str:
    """
    Strip Discord @everyone / @here from admin-sent messages so a
    compromised admin account can't mass-ping all server members.
    Uses zero-width space to break the mention without altering readability.
    """
    text = text.replace("@everyone", "@\u200beveryone")
    text = text.replace("@here",     "@\u200bhere")
    return text


# ── Language tone notes ───────────────────────────────────────────────────────
def lang_note_for(language: str) -> str:
    if language == "Hindi":
        return "\nReply in casual Hinglish — mix Hindi+English naturally. Use 'yaar', 'bhai', 'arre'. NOT formal Hindi."
    if language == "Bengali":
        return "\nReply in casual Bengali — mix Bengali+English naturally. Use 'ki bolcho', 'bhai', 'dada'."
    if language == "Japanese":
        return "\nReply in casual Japanese — mix Japanese+English naturally. Use 'yabai!', 'sugoi!', 'nani?'."
    return ""


# ── Groq responses ────────────────────────────────────────────────────────────
_SYSTEM_BASE = (
    "You are KamiAI — the God of Anime & Manga Knowledge! ⛩️\n"
    "Use the provided context AND your own knowledge. "
    "Be enthusiastic, friendly, and knowledgeable. "
    "NEVER recommend hentai or adult content. "
    "Format lists as: 1. **Title** — description. "
    "NEVER use ## or ### headers."
)


def ask_groq(
    question: str,
    context: list[str],
    chat_history: list[dict],
    user_language: str = "English",
    username: str = "nakama",
    max_tokens: int = 500,
) -> str:
    """Synchronous Groq call — use in Discord bot or via ask_groq_async in FastAPI."""
    context_text = "\n---\n".join(context) if context else "No specific data found — use your knowledge."
    system = _SYSTEM_BASE + lang_note_for(user_language)

    messages = [{"role": "system", "content": system}]
    messages.extend(chat_history[-6:])
    messages.append({
        "role": "user",
        "content": f"Context:\n{context_text}\n\nQuestion: {question}",
    })

    try:
        r = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=messages,
            max_tokens=max_tokens,
        )
        return r.choices[0].message.content
    except Exception as e:
        print(f"Groq error: {e}")
        return f"Gomen nasai {username}! 😅 AI brain is resting — try again in a moment! ⛩️"


async def ask_groq_async(
    question: str,
    context: list[str],
    chat_history: list[dict],
    user_language: str = "English",
    username: str = "nakama",
    max_tokens: int = 500,
) -> str:
    """
    Non-blocking wrapper for FastAPI handlers.
    Runs the synchronous Groq call in a thread pool so the event loop
    is never blocked during the API round-trip.
    """
    return await asyncio.to_thread(
        ask_groq, question, context, chat_history, user_language, username, max_tokens
    )


def casual_response(
    question: str,
    chat_history: list[dict],
    user_language: str = "English",
    username: str = "nakama",
) -> str:
    """Synchronous casual response — use in Discord bot."""
    system = (
        "You are KamiAI — God of Anime & Manga! ⛩️ "
        "Be casual, fun, enthusiastic. Use Japanese words naturally. "
        "Keep replies to 2-4 sentences max. "
        "Always subtly invite them to ask about anime/manga."
        + lang_note_for(user_language)
    )
    messages = [{"role": "system", "content": system}]
    messages.extend(chat_history[-6:])
    messages.append({"role": "user", "content": question})

    try:
        r = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=messages,
            max_tokens=200,
        )
        return r.choices[0].message.content.strip()
    except Exception as e:
        print(f"Groq error: {e}")
        return f"Yo {username}! 😄 KamiAI is here! Ask me anything about anime & manga ⛩️"


async def casual_response_async(
    question: str,
    chat_history: list[dict],
    user_language: str = "English",
    username: str = "nakama",
) -> str:
    """Non-blocking wrapper for FastAPI handlers."""
    return await asyncio.to_thread(
        casual_response, question, chat_history, user_language, username
    )