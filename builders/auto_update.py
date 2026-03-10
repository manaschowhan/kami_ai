import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import *

import requests
import json
import time
import numpy as np
import pickle
import faiss
from sentence_transformers import SentenceTransformer

print("🔄 KamiAI Auto-Updater Starting...")

# ─────────────────────────────────────
# STEP 1: Load existing database
# ─────────────────────────────────────
print("\n📂 Loading existing database...")

with open(ANIME_DATA_PATH, "r", encoding="utf-8") as f:
    existing_anime = json.load(f)

with open(MANGA_DATA_PATH, "r", encoding="utf-8") as f:
    existing_manga = json.load(f)

# Build set of existing titles for fast lookup
existing_anime_titles = {a["title"].lower().strip() for a in existing_anime}
existing_manga_titles = {m["title"].lower().strip() for m in existing_manga}

print(f"✅ Existing anime: {len(existing_anime):,}")
print(f"✅ Existing manga: {len(existing_manga):,}")

# ─────────────────────────────────────
# STEP 2: Fetch latest anime from Jikan
# ─────────────────────────────────────
def fetch_latest_anime(pages=10):
    """Fetch latest/recent anime from Jikan"""
    new_anime = []
    print(f"\n📡 Fetching latest anime ({pages} pages)...")

    for page in range(1, pages + 1):
        # Fetch by recent/latest
        url = f"https://api.jikan.moe/v4/anime?page={page}&limit=25&order_by=start_date&sort=desc"
        try:
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                for anime in data["data"]:
                    title = anime.get("title", "").lower().strip()
                    # Only add if not already in database
                    if title and title not in existing_anime_titles:
                        new_anime.append({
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
                print(f"  Page {page}/{pages} — New anime found: {len(new_anime)}")
                time.sleep(1.2)
            elif response.status_code == 429:
                print("  Rate limited, waiting 5s...")
                time.sleep(5)
        except Exception as e:
            print(f"  Error: {e}")
            time.sleep(3)

    return new_anime

def fetch_latest_manga(pages=10):
    """Fetch latest manga from Jikan"""
    new_manga = []
    print(f"\n📡 Fetching latest manga ({pages} pages)...")

    for page in range(1, pages + 1):
        url = f"https://api.jikan.moe/v4/manga?page={page}&limit=25&order_by=start_date&sort=desc"
        try:
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                for manga in data["data"]:
                    title = manga.get("title", "").lower().strip()
                    if title and title not in existing_manga_titles:
                        new_manga.append({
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
                print(f"  Page {page}/{pages} — New manga found: {len(new_manga)}")
                time.sleep(1.2)
            elif response.status_code == 429:
                print("  Rate limited, waiting 5s...")
                time.sleep(5)
        except Exception as e:
            print(f"  Error: {e}")
            time.sleep(3)

    return new_manga

# ─────────────────────────────────────
# STEP 3: Embed and add new entries
# ─────────────────────────────────────
def embed_new_entries(new_anime, new_manga):
    """Embed new entries and add to existing database"""
    if not new_anime and not new_manga:
        print("\n✅ Database is already up to date! No new entries found.")
        return False

    print(f"\n🧠 Embedding {len(new_anime)} new anime and {len(new_manga)} new manga...")
    embed_model = SentenceTransformer(EMBEDDING_MODEL)

    # Load existing embeddings and documents
    existing_embeddings = np.load(EMBEDDINGS_PATH)
    with open(DOCUMENTS_PATH, "rb") as f:
        existing_documents = pickle.load(f)

    new_embeddings = []
    new_documents = []

    # Embed new anime
    for i, anime in enumerate(new_anime):
        text = f"""
        MEDIA TYPE: anime
        Title: {anime.get('title', 'Unknown')}
        English Title: {anime.get('title_english', 'Unknown')}
        Release Date: {anime.get('release_date', 'Unknown')}
        End Date: {anime.get('end_date', 'Unknown')}
        Episodes: {anime.get('episodes', 'Unknown')}
        Status: {anime.get('status', 'Unknown')}
        Genres: {', '.join(anime.get('genres', []))}
        Studio: {anime.get('studio', 'Unknown')}
        Rating: {anime.get('rating', 'Unknown')}
        Type: {anime.get('type', 'Unknown')}
        Synopsis: {anime.get('synopsis', 'No synopsis available')}
        """
        new_embeddings.append(embed_model.encode(text))
        new_documents.append(text)

        if (i + 1) % 50 == 0:
            print(f"  Anime: {i+1}/{len(new_anime)} embedded...")

    # Embed new manga
    for i, manga in enumerate(new_manga):
        text = f"""
        MEDIA TYPE: manga
        Title: {manga.get('title', 'Unknown')}
        English Title: {manga.get('title_english', 'Unknown')}
        Publish Start: {manga.get('publish_start', 'Unknown')}
        Publish End: {manga.get('publish_end', 'Unknown')}
        Chapters: {manga.get('chapters', 'Unknown')}
        Volumes: {manga.get('volumes', 'Unknown')}
        Status: {manga.get('status', 'Unknown')}
        Genres: {', '.join(manga.get('genres', []))}
        Authors: {', '.join(manga.get('authors', []))}
        Rating: {manga.get('rating', 'Unknown')}
        Type: {manga.get('type', 'Unknown')}
        Synopsis: {manga.get('synopsis', 'No synopsis available')}
        """
        new_embeddings.append(embed_model.encode(text))
        new_documents.append(text)

        if (i + 1) % 50 == 0:
            print(f"  Manga: {i+1}/{len(new_manga)} embedded...")

    # Combine old + new
    print("\n💾 Saving updated database...")
    all_embeddings = np.vstack([existing_embeddings, np.array(new_embeddings)])
    all_documents = existing_documents + new_documents

    # Save updated embeddings and documents
    np.save(EMBEDDINGS_PATH, all_embeddings)
    with open(DOCUMENTS_PATH, "wb") as f:
        pickle.dump(all_documents, f)

    # Update anime and manga JSON files
    updated_anime = existing_anime + new_anime
    updated_manga = existing_manga + new_manga

    with open(ANIME_DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(updated_anime, f, ensure_ascii=False, indent=2)

    with open(MANGA_DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(updated_manga, f, ensure_ascii=False, indent=2)

    print(f"✅ Added {len(new_anime)} anime and {len(new_manga)} manga!")
    print(f"✅ Total entries now: {len(all_documents):,}")
    return True

# ─────────────────────────────────────
# STEP 4: Rebuild FAISS index
# ─────────────────────────────────────
def rebuild_faiss():
    """Rebuild FAISS index with updated embeddings"""
    print("\n⚡ Rebuilding FAISS index...")
    embeddings = np.load(EMBEDDINGS_PATH).astype('float32')
    faiss.normalize_L2(embeddings)

    dimension = embeddings.shape[1]
    index = faiss.IndexFlatIP(dimension)
    index.add(embeddings)

    faiss.write_index(index, FAISS_INDEX_PATH)
    print(f"✅ FAISS index rebuilt with {index.ntotal:,} entries!")

# ─────────────────────────────────────
# STEP 5: Rebuild genre lists
# ─────────────────────────────────────
def rebuild_genre_lists():
    """Rebuild top anime by genre list"""
    print("\n🎭 Rebuilding genre lists...")
    with open(ANIME_DATA_PATH, "r", encoding="utf-8") as f:
        anime_list = json.load(f)

    genre_top = {}
    for anime in anime_list:
        try:
            rating = float(anime.get("rating", 0) or 0)
            if rating < MIN_RATING:
                continue
        except:
            continue

        try:
            episodes = int(anime.get("episodes", 0) or 0)
            if episodes < MIN_EPISODES:
                continue
        except:
            pass

        genres = anime.get("genres", [])
        for genre in genres:
            genre_lower = genre.lower()
            if genre_lower not in genre_top:
                genre_top[genre_lower] = []
            genre_top[genre_lower].append({
                "title":         anime.get("title", "Unknown"),
                "title_english": anime.get("title_english", "Unknown"),
                "rating":        rating,
                "episodes":      anime.get("episodes", "Unknown"),
                "status":        anime.get("status", "Unknown"),
                "genres":        genres,
                "studio":        anime.get("studio", "Unknown"),
            })

    for genre in genre_top:
        genre_top[genre] = sorted(
            genre_top[genre],
            key=lambda x: x["rating"],
            reverse=True
        )[:50]

    with open(TOP_ANIME_PATH, "w", encoding="utf-8") as f:
        json.dump(genre_top, f, ensure_ascii=False, indent=2)

    print(f"✅ Genre lists rebuilt for {len(genre_top)} genres!")

# ─────────────────────────────────────
# RUN EVERYTHING
# ─────────────────────────────────────
new_anime  = fetch_latest_anime(pages=10)
new_manga  = fetch_latest_manga(pages=10)
updated    = embed_new_entries(new_anime, new_manga)

if updated:
    rebuild_faiss()
    rebuild_genre_lists()
    print("\n🎉 KamiAI database successfully updated!")
else:
    print("\n✅ Everything is already up to date!")

print("\n⛩️  KamiAI is ready with the latest data!")