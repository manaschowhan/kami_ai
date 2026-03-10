import requests
import json
import time
import os

all_anime = []
seen_titles = set()

def normalize_title(title):
    return title.lower().strip() if title else ""

def add_anime(anime_info):
    key = normalize_title(anime_info["title"])
    if key and key not in seen_titles:
        seen_titles.add(key)
        all_anime.append(anime_info)

# ─────────────────────────────────────────
# SOURCE 1: Jikan (MyAnimeList)
# ─────────────────────────────────────────
def fetch_jikan():
    print("\n📡 Fetching from Jikan (MyAnimeList)...")
    page = 1
    while True:
        url = f"https://api.jikan.moe/v4/anime?page={page}&limit=25"
        try:
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                animes = data["data"]
                if not animes:
                    break
                for anime in animes:
                    add_anime({
                        "title":         anime.get("title", "Unknown"),
                        "title_english": anime.get("title_english", "Unknown"),
                        "release_date":  anime.get("aired", {}).get("from", "Unknown"),
                        "end_date":      anime.get("aired", {}).get("to", "Unknown"),
                        "episodes":      anime.get("episodes", "Unknown"),
                        "status":        anime.get("status", "Unknown"),
                        "genres":        [g["name"] for g in anime.get("genres", [])],
                        "studio":        anime.get("studios", [{}])[0].get("name", "Unknown") if anime.get("studios") else "Unknown",
                        "rating":        anime.get("score", "Unknown"),
                        "synopsis":      anime.get("synopsis", "No synopsis available"),
                        "type":          anime.get("type", "Unknown"),
                        "source":        "MyAnimeList"
                    })
                last_page = data.get("pagination", {}).get("last_visible_page", "?")
                print(f"  Page {page}/{last_page} — Total so far: {len(all_anime)}")
                if not data.get("pagination", {}).get("has_next_page", False):
                    break
                page += 1
                time.sleep(1.2)
            elif response.status_code == 429:
                print(f"  Rate limited, waiting 5s...")
                time.sleep(5)
            else:
                print(f"  Error {response.status_code} on page {page}, retrying...")
                time.sleep(3)
        except Exception as e:
            print(f"  Connection error: {e}, retrying...")
            time.sleep(5)
    print(f"✅ Jikan done! Total unique anime: {len(all_anime)}")

# ─────────────────────────────────────────
# SOURCE 2: AniList
# ─────────────────────────────────────────
def fetch_anilist():
    print("\n📡 Fetching from AniList...")
    page = 1
    while True:
        query = """
        query ($page: Int) {
            Page(page: $page, perPage: 50) {
                pageInfo { hasNextPage currentPage lastPage }
                media(type: ANIME, sort: POPULARITY_DESC) {
                    title { romaji english }
                    startDate { year month day }
                    endDate { year month day }
                    episodes
                    status
                    genres
                    studios(isMain: true) { nodes { name } }
                    averageScore
                    description(asHtml: false)
                    format
                }
            }
        }
        """
        try:
            response = requests.post(
                "https://graphql.anilist.co",
                json={"query": query, "variables": {"page": page}},
                timeout=10
            )
            if response.status_code == 200:
                data = response.json()
                media_list = data["data"]["Page"]["media"]
                page_info = data["data"]["Page"]["pageInfo"]
                for anime in media_list:
                    start = anime.get("startDate", {})
                    end = anime.get("endDate", {})
                    release = f"{start.get('year', '?')}-{str(start.get('month', '?')).zfill(2)}-{str(start.get('day', '?')).zfill(2)}" if start.get("year") else "Unknown"
                    end_date = f"{end.get('year', '?')}-{str(end.get('month', '?')).zfill(2)}-{str(end.get('day', '?')).zfill(2)}" if end.get("year") else "Unknown"
                    studios = anime.get("studios", {}).get("nodes", [])
                    add_anime({
                        "title":         anime["title"].get("romaji", "Unknown"),
                        "title_english": anime["title"].get("english", "Unknown"),
                        "release_date":  release,
                        "end_date":      end_date,
                        "episodes":      anime.get("episodes", "Unknown"),
                        "status":        anime.get("status", "Unknown"),
                        "genres":        anime.get("genres", []),
                        "studio":        studios[0]["name"] if studios else "Unknown",
                        "rating":        anime.get("averageScore", "Unknown"),
                        "synopsis":      anime.get("description", "No synopsis available"),
                        "type":          anime.get("format", "Unknown"),
                        "source":        "AniList"
                    })
                print(f"  Page {page}/{page_info.get('lastPage', '?')} — Total unique anime: {len(all_anime)}")
                if not page_info.get("hasNextPage", False):
                    break
                page += 1
                time.sleep(1)
            elif response.status_code == 429:
                print("  Rate limited, waiting 10s...")
                time.sleep(10)
            else:
                print(f"  Error {response.status_code}, retrying...")
                time.sleep(3)
        except Exception as e:
            print(f"  Connection error: {e}, retrying...")
            time.sleep(5)
    print(f"✅ AniList done! Total unique anime: {len(all_anime)}")

# ─────────────────────────────────────────
# SOURCE 3: Kitsu
# ─────────────────────────────────────────
def fetch_kitsu():
    print("\n📡 Fetching from Kitsu...")
    url = "https://kitsu.app/api/edge/anime?page[limit]=20&page[offset]=0&sort=-popularityRank"
    page = 1
    while url:
        try:
            response = requests.get(url, timeout=10, headers={"Accept": "application/vnd.api+json"})
            if response.status_code == 200:
                data = response.json()
                for anime in data["data"]:
                    attrs = anime.get("attributes", {})
                    genres = []
                    add_anime({
                        "title":         attrs.get("canonicalTitle", "Unknown"),
                        "title_english": attrs.get("titles", {}).get("en", "Unknown"),
                        "release_date":  attrs.get("startDate", "Unknown"),
                        "end_date":      attrs.get("endDate", "Unknown"),
                        "episodes":      attrs.get("episodeCount", "Unknown"),
                        "status":        attrs.get("status", "Unknown"),
                        "genres":        [],
                        "studio":        "Unknown",
                        "rating":        attrs.get("averageRating", "Unknown"),
                        "synopsis":      attrs.get("synopsis", "No synopsis available"),
                        "type":          attrs.get("subtype", "Unknown"),
                        "source":        "Kitsu"
                    })
                url = data.get("links", {}).get("next", None)
                print(f"  Page {page} — Total unique anime: {len(all_anime)}")
                page += 1
                time.sleep(1)
            elif response.status_code == 429:
                print("  Rate limited, waiting 5s...")
                time.sleep(5)
            else:
                print(f"  Error {response.status_code}, retrying...")
                time.sleep(3)
        except Exception as e:
            print(f"  Connection error: {e}, retrying...")
            time.sleep(5)
    print(f"✅ Kitsu done! Total unique anime: {len(all_anime)}")

# ─────────────────────────────────────────
# RUN ALL & SAVE
# ─────────────────────────────────────────
print("🎌 Starting full anime database fetch from 3 sources!")
print("⏱️  This will take 30-60 minutes. Don't close the terminal!\n")

fetch_jikan()
fetch_anilist()
fetch_kitsu()

os.makedirs("data", exist_ok=True)
with open("data/anime_data.json", "w", encoding="utf-8") as f:
    json.dump(all_anime, f, ensure_ascii=False, indent=2)

print(f"\n🎉 ALL DONE! Fetched {len(all_anime)} unique anime from 3 sources!")
print("Saved to data/anime_data.json")

# ─────────────────────────────────────────
# MANGA FETCHING
# ─────────────────────────────────────────

all_manga = []
seen_manga_titles = set()

def add_manga(manga_info):
    key = manga_info["title"].lower().strip() if manga_info["title"] else ""
    if key and key not in seen_manga_titles:
        seen_manga_titles.add(key)
        all_manga.append(manga_info)

def fetch_jikan_manga():
    print("\n📡 Fetching Manga from Jikan (MyAnimeList)...")
    page = 1
    while True:
        url = f"https://api.jikan.moe/v4/manga?page={page}&limit=25"
        try:
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                mangas = data["data"]
                if not mangas:
                    break
                for manga in mangas:
                    add_manga({
                        "title":         manga.get("title", "Unknown"),
                        "title_english": manga.get("title_english", "Unknown"),
                        "publish_start": manga.get("published", {}).get("from", "Unknown"),
                        "publish_end":   manga.get("published", {}).get("to", "Unknown"),
                        "chapters":      manga.get("chapters", "Unknown"),
                        "volumes":       manga.get("volumes", "Unknown"),
                        "status":        manga.get("status", "Unknown"),
                        "genres":        [g["name"] for g in manga.get("genres", [])],
                        "authors":       [a["name"] for a in manga.get("authors", [])],
                        "rating":        manga.get("score", "Unknown"),
                        "synopsis":      manga.get("synopsis", "No synopsis available"),
                        "type":          manga.get("type", "Unknown"),
                        "source":        "MyAnimeList",
                        "media_type":    "manga"
                    })
                last_page = data.get("pagination", {}).get("last_visible_page", "?")
                print(f"  Page {page}/{last_page} — Total manga: {len(all_manga)}")
                if not data.get("pagination", {}).get("has_next_page", False):
                    break
                page += 1
                time.sleep(1.2)
            elif response.status_code == 429:
                print("  Rate limited, waiting 5s...")
                time.sleep(5)
            else:
                print(f"  Error {response.status_code}, retrying...")
                time.sleep(3)
        except Exception as e:
            print(f"  Connection error: {e}, retrying...")
            time.sleep(5)
    print(f"✅ Jikan Manga done! Total manga: {len(all_manga)}")

def fetch_anilist_manga():
    print("\n📡 Fetching Manga from AniList...")
    page = 1
    while True:
        query = """
        query ($page: Int) {
            Page(page: $page, perPage: 50) {
                pageInfo { hasNextPage currentPage lastPage }
                media(type: MANGA, sort: POPULARITY_DESC) {
                    title { romaji english }
                    startDate { year month day }
                    endDate { year month day }
                    chapters
                    volumes
                    status
                    genres
                    staff(perPage: 2) { nodes { name { full } } }
                    averageScore
                    description(asHtml: false)
                    format
                }
            }
        }
        """
        try:
            response = requests.post(
                "https://graphql.anilist.co",
                json={"query": query, "variables": {"page": page}},
                timeout=10
            )
            if response.status_code == 200:
                data = response.json()
                media_list = data["data"]["Page"]["media"]
                page_info = data["data"]["Page"]["pageInfo"]
                for manga in media_list:
                    start = manga.get("startDate", {})
                    end = manga.get("endDate", {})
                    release = f"{start.get('year','?')}-{str(start.get('month','?')).zfill(2)}-{str(start.get('day','?')).zfill(2)}" if start.get("year") else "Unknown"
                    end_date = f"{end.get('year','?')}-{str(end.get('month','?')).zfill(2)}-{str(end.get('day','?')).zfill(2)}" if end.get("year") else "Unknown"
                    staff = manga.get("staff", {}).get("nodes", [])
                    add_manga({
                        "title":         manga["title"].get("romaji", "Unknown"),
                        "title_english": manga["title"].get("english", "Unknown"),
                        "publish_start": release,
                        "publish_end":   end_date,
                        "chapters":      manga.get("chapters", "Unknown"),
                        "volumes":       manga.get("volumes", "Unknown"),
                        "status":        manga.get("status", "Unknown"),
                        "genres":        manga.get("genres", []),
                        "authors":       [s["name"]["full"] for s in staff],
                        "rating":        manga.get("averageScore", "Unknown"),
                        "synopsis":      manga.get("description", "No synopsis available"),
                        "type":          manga.get("format", "Unknown"),
                        "source":        "AniList",
                        "media_type":    "manga"
                    })
                print(f"  Page {page}/{page_info.get('lastPage','?')} — Total manga: {len(all_manga)}")
                if not page_info.get("hasNextPage", False):
                    break
                page += 1
                time.sleep(1)
            elif response.status_code == 429:
                print("  Rate limited, waiting 10s...")
                time.sleep(10)
            else:
                print(f"  Error {response.status_code}, retrying...")
                time.sleep(3)
        except Exception as e:
            print(f"  Connection error: {e}, retrying...")
            time.sleep(5)
    print(f"✅ AniList Manga done! Total manga: {len(all_manga)}")

# Run manga fetching
print("\n🎌 Starting Manga Database Fetch!")
print("⏱️  This will take 20-30 minutes. Don't close the terminal!\n")

fetch_jikan_manga()
fetch_anilist_manga()

# Save manga data
with open("data/manga_data.json", "w", encoding="utf-8") as f:
    json.dump(all_manga, f, ensure_ascii=False, indent=2)

print(f"\n🎉 MANGA DONE! Fetched {len(all_manga)} unique manga!")
print("Saved to data/manga_data.json")