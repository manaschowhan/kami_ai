import json
import numpy as np
from sentence_transformers import SentenceTransformer
import pickle
import os

# Load anime data
print("Loading anime data...")
with open("data/anime_data.json", "r", encoding="utf-8") as f:
    anime_list = json.load(f)

# Load manga data
print("Loading manga data...")
with open("data/manga_data.json", "r", encoding="utf-8") as f:
    manga_list = json.load(f)

print(f"Total anime: {len(anime_list)}")
print(f"Total manga: {len(manga_list)}")
print(f"Total entries: {len(anime_list) + len(manga_list)}")

# Load embedding model
print("\nLoading embedding model...")
model = SentenceTransformer("all-MiniLM-L6-v2")

embeddings = []
documents = []

# Embed anime
print("\nEmbedding anime data...")
for i, anime in enumerate(anime_list):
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
    embeddings.append(model.encode(text))
    documents.append(text)

    if (i + 1) % 500 == 0:
        print(f"  Anime: {i + 1}/{len(anime_list)} embedded...")

print(f"✅ Anime embedding done!")

# Embed manga
print("\nEmbedding manga data...")
for i, manga in enumerate(manga_list):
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
    embeddings.append(model.encode(text))
    documents.append(text)

    if (i + 1) % 500 == 0:
        print(f"  Manga: {i + 1}/{len(manga_list)} embedded...")

print(f"✅ Manga embedding done!")

# Save everything
print("\nSaving to disk...")
np.save("data/embeddings.npy", np.array(embeddings))
with open("data/documents.pkl", "wb") as f:
    pickle.dump(documents, f)

print(f"\n🎉 ALL DONE!")
print(f"✅ Total entries embedded: {len(embeddings)}")
print(f"✅ Saved to data/embeddings.npy")
print(f"✅ Saved to data/documents.pkl")