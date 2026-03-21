"""
⛩️ KamiAI — Shared API helpers (AniList, Jikan, Google, MangaDex, Crunchyroll)
All HTTP calls use httpx.AsyncClient so they don't block FastAPI's event loop.
Results for expensive/shared queries are TTL-cached in core.ai._cache.

Fixes applied:
  - build_context() uses asyncio.gather() for parallel AniList + Google calls
    instead of serial await — saves ~300-600ms on recency queries
"""
import re
import asyncio
import datetime
import httpx
from config import GOOGLE_API_KEY, GOOGLE_CX
from core.ai import cache_get, cache_set

_ANILIST = "https://graphql.anilist.co"
_JIKAN   = "https://api.jikan.moe/v4"
_TIMEOUT = 10


# ── AniList ───────────────────────────────────────────────────────────────────
async def anilist_query(query: str, variables: dict = {}) -> dict:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            r = await c.post(
                _ANILIST,
                json={"query": query, "variables": variables},
                headers={"Content-Type": "application/json"},
            )
            if r.status_code == 200:
                return r.json().get("data", {})
    except Exception as e:
        print(f"AniList error: {e}")
    return {}


async def search_anime_anilist(query: str, limit: int = 5) -> list:
    data = await anilist_query("""
    query($search: String, $limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(search: $search, type: ANIME, isAdult: false, sort: SEARCH_MATCH) {
                id title { english romaji }
                averageScore episodes status format genres
                description(asHtml: false)
                coverImage { medium } siteUrl
                studios(isMain: true) { nodes { name } }
            }
        }
    }
    """, {"search": query, "limit": limit})
    return data.get("Page", {}).get("media", [])


async def search_manga_anilist(query: str, limit: int = 5) -> list:
    data = await anilist_query("""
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


async def get_trending_anime(limit: int = 10) -> list:
    cached = cache_get("trending", ttl=300)
    if cached is not None:
        return cached
    data = await anilist_query("""
    query($limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(sort: TRENDING_DESC, type: ANIME, isAdult: false) {
                id title { english romaji }
                averageScore episodes status genres
                coverImage { medium } siteUrl
            }
        }
    }
    """, {"limit": limit})
    result = data.get("Page", {}).get("media", [])
    cache_set("trending", result)
    return result


async def get_top_anime(limit: int = 15) -> list:
    cached = cache_get("top_anime", ttl=600)
    if cached is not None:
        return cached
    data = await anilist_query("""
    query($limit: Int) {
        Page(page: 1, perPage: $limit) {
            media(sort: SCORE_DESC, type: ANIME, isAdult: false, format_in: [TV, MOVIE]) {
                id title { english romaji }
                averageScore episodes genres format siteUrl
            }
        }
    }
    """, {"limit": limit})
    result = data.get("Page", {}).get("media", [])
    cache_set("top_anime", result)
    return result


async def get_genre_anime(genre: str, limit: int = 10) -> list:
    key = f"genre_{genre.lower()}"
    cached = cache_get(key, ttl=300)
    if cached is not None:
        return cached
    data = await anilist_query("""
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
    result = data.get("Page", {}).get("media", [])
    cache_set(key, result)
    return result


async def get_current_season() -> tuple[str, int, list]:
    now = datetime.datetime.now()
    month = now.month
    year = now.year
    if month in [1, 2, 3]:   season = "WINTER"
    elif month in [4, 5, 6]: season = "SPRING"
    elif month in [7, 8, 9]: season = "SUMMER"
    else:                     season = "FALL"

    key = f"season_{season}_{year}"
    cached = cache_get(key, ttl=600)
    if cached is not None:
        return season, year, cached

    data = await anilist_query("""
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
    """, {"season": season, "year": year, "limit": 15})
    result = data.get("Page", {}).get("media", [])
    cache_set(key, result)
    return season, year, result


async def get_todays_schedule() -> tuple[str | None, list]:
    try:
        now   = datetime.datetime.now()
        start = int(datetime.datetime(now.year, now.month, now.day, 0, 0).timestamp())
        end   = int(datetime.datetime(now.year, now.month, now.day, 23, 59).timestamp())
        today = now.strftime("%A")

        key = f"schedule_{now.strftime('%Y%m%d')}"
        cached = cache_get(key, ttl=900)
        if cached is not None:
            return today, cached

        data = await anilist_query("""
        query($start: Int, $end: Int) {
            Page(page: 1, perPage: 30) {
                airingSchedules(airingAt_greater: $start, airingAt_lesser: $end, sort: TIME) {
                    airingAt episode
                    media {
                        title { english romaji }
                        averageScore genres format episodes
                        coverImage { medium } siteUrl isAdult
                    }
                }
            }
        }
        """, {"start": start, "end": end})

        schedules = data.get("Page", {}).get("airingSchedules", [])
        result = []
        for item in schedules:
            media = item.get("media", {})
            if media.get("isAdult"):
                continue
            title = media.get("title", {}).get("english") or media.get("title", {}).get("romaji", "?")
            score = media.get("averageScore")
            result.append({
                "title":       title,
                "episode":     item.get("episode", "?"),
                "rating":      round(score / 10, 1) if score else "N/A",
                "genres":      media.get("genres", [])[:3],
                "airing_time": datetime.datetime.fromtimestamp(item["airingAt"]).strftime("%H:%M"),
                "url":         media.get("siteUrl", "https://anilist.co"),
                "image":       media.get("coverImage", {}).get("medium"),
            })
        cache_set(key, result)
        return today, result
    except Exception as e:
        print(f"Schedule error: {e}")
        return None, []


async def get_character_info(name: str) -> dict | None:
    data = await anilist_query("""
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


async def get_upcoming_anime(limit: int = 10) -> list:
    cached = cache_get("upcoming", ttl=1800)
    if cached is not None:
        return cached
    data = await anilist_query("""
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
    result = data.get("Page", {}).get("media", [])
    cache_set("upcoming", result)
    return result


# ── Context builder for Groq ──────────────────────────────────────────────────
_RECENT_KEYWORDS = frozenset(["latest", "recent", "new", "2024", "2025", "2026", "announced", "upcoming"])


async def build_context(query: str, media_type: str = "anime") -> list[str]:
    """
    Search AniList (with Jikan fallback) and return a list of
    context strings ready to be passed to ask_groq().

    For recency-sensitive queries, AniList search and Google search are
    fired in parallel with asyncio.gather() instead of serially.
    """
    needs_recency = any(kw in query.lower() for kw in _RECENT_KEYWORDS)

    if media_type == "manga":
        search_coro = search_manga_anilist(query, 5)
    else:
        search_coro = search_anime_anilist(query, 5)

    if needs_recency:
        # Run both in parallel — saves 300-600ms on recency queries
        results, google_raw = await asyncio.gather(
            search_coro,
            google_search(f"anime {query}", 3),
        )
    else:
        results    = await search_coro
        google_raw = []

    # Fall back to Jikan if AniList returned nothing
    if not results:
        return await jikan_search(query)

    context = []
    for m in results:
        title  = m.get("title", {}).get("english") or m.get("title", {}).get("romaji", "?")
        score  = round(m["averageScore"] / 10, 1) if m.get("averageScore") else "N/A"
        genres = ", ".join(m.get("genres", [])[:4])
        desc   = (m.get("description") or "")[:250].replace("<br>", "").replace("<i>", "").replace("</i>", "")
        eps    = m.get("episodes") or m.get("chapters", "?")
        status = m.get("status", "?")
        context.append(
            f"Title: {title}\nScore: {score}/10\nEpisodes/Chapters: {eps}\n"
            f"Status: {status}\nGenres: {genres}\nDescription: {desc}"
        )

    context += [f"Source: {r['title']}\nInfo: {r['snippet']}" for r in google_raw]
    return context


# ── Jikan ─────────────────────────────────────────────────────────────────────
async def jikan_search(query: str, limit: int = 5) -> list[str]:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            r = await c.get(
                f"{_JIKAN}/anime",
                params={"q": query, "limit": limit, "order_by": "score", "sort": "desc"},
            )
            if r.status_code == 200:
                results = []
                for a in r.json().get("data", []):
                    if a.get("rating") == "Rx - Hentai":
                        continue
                    results.append(
                        f"Title: {a.get('title')}\nScore: {a.get('score')}\n"
                        f"Episodes: {a.get('episodes')}\nStatus: {a.get('status')}\n"
                        f"Synopsis: {(a.get('synopsis') or '')[:200]}"
                    )
                return results
    except Exception as e:
        print(f"Jikan error: {e}")
    return []


async def get_anime_news(limit: int = 6) -> list:
    cached = cache_get("anime_news", ttl=600)
    if cached is not None:
        return cached
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            r = await c.get(f"{_JIKAN}/news", params={"type": "anime", "limit": limit})
            if r.status_code == 200:
                result = r.json().get("data", [])
                cache_set("anime_news", result)
                return result
    except Exception as e:
        print(f"Jikan news error: {e}")
    return []


async def get_voice_cast(anime_name: str) -> tuple[str | None, list]:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            r = await c.get(f"{_JIKAN}/anime", params={"q": anime_name, "limit": 1})
            if r.status_code != 200:
                return None, []
            data = r.json().get("data", [])
            if not data:
                return None, []
            anime_id    = data[0]["mal_id"]
            anime_title = data[0]["title"]
            r2 = await c.get(f"{_JIKAN}/anime/{anime_id}/characters")
            if r2.status_code != 200:
                return anime_title, []
            cast = []
            for char in r2.json().get("data", [])[:8]:
                character    = char.get("character", {})
                voice_actors = char.get("voice_actors", [])
                ja_va = next((va for va in voice_actors if va.get("language") == "Japanese"), None)
                if ja_va:
                    cast.append({
                        "character":   character.get("name", "?"),
                        "voice_actor": ja_va.get("person", {}).get("name", "?"),
                    })
            return anime_title, cast
    except Exception as e:
        print(f"Voice cast error: {e}")
        return None, []


async def fetch_anime_image(title: str) -> str | None:
    """Quick cover image fetch for web chat responses."""
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{_JIKAN}/anime", params={"q": title, "limit": 1})
            if r.status_code == 200:
                data = r.json().get("data", [])
                if data:
                    return data[0].get("images", {}).get("jpg", {}).get("large_image_url")
    except Exception:
        pass
    return None


# ── MangaDex ──────────────────────────────────────────────────────────────────
async def get_latest_chapters(limit: int = 8) -> list:
    cached = cache_get("latest_chapters", ttl=300)
    if cached is not None:
        return cached
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            r = await c.get(
                "https://api.mangadex.org/chapter",
                params={
                    "limit": limit,
                    "order[publishAt]": "desc",
                    "translatedLanguage[]": "en",
                    "contentRating[]": ["safe", "suggestive"],
                    "includes[]": "manga",
                },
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
                    chapters.append({
                        "manga":   manga_title,
                        "chapter": attrs.get("chapter", "?"),
                        "title":   attrs.get("title", ""),
                        "url":     f"https://mangadex.org/chapter/{ch['id']}",
                    })
                cache_set("latest_chapters", chapters)
                return chapters
    except Exception as e:
        print(f"MangaDex error: {e}")
    return []


# ── Crunchyroll RSS ───────────────────────────────────────────────────────────
async def get_crunchyroll_episodes(limit: int = 8) -> list:
    cached = cache_get("crunchyroll", ttl=300)
    if cached is not None:
        return cached
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            r = await c.get(
                "https://www.crunchyroll.com/rss/anime",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            if r.status_code == 200:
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
                            "date":  date.group(1).strip()[:16] if date else "",
                        })
                cache_set("crunchyroll", results)
                return results
    except Exception as e:
        print(f"Crunchyroll error: {e}")
    return []


# ── Google Search ─────────────────────────────────────────────────────────────
async def google_search(query: str, num: int = 5) -> list[dict]:
    if not GOOGLE_API_KEY or not GOOGLE_CX:
        return []
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            r = await c.get(
                "https://www.googleapis.com/customsearch/v1",
                params={"key": GOOGLE_API_KEY, "cx": GOOGLE_CX, "q": query, "num": num},
            )
            if r.status_code == 200:
                return [
                    {"title": i.get("title", ""), "snippet": i.get("snippet", ""), "link": i.get("link", "")}
                    for i in r.json().get("items", [])
                ]
    except Exception as e:
        print(f"Google search error: {e}")
    return []


async def get_youtube_trailer(anime_name: str) -> dict:
    results = await google_search(f"{anime_name} anime official trailer site:youtube.com", 3)
    for r in results:
        url = r.get("link", "")
        if "youtube.com/watch" in url or "youtu.be" in url:
            return {"title": r.get("title", ""), "url": url}
    from urllib.parse import quote
    return {
        "title": f"{anime_name} Trailer",
        "url":   f"https://www.youtube.com/results?search_query={quote(anime_name + ' anime official trailer')}",
    }