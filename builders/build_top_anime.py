import json
import os

print("Loading anime database...")
with open("data/anime_data.json", "r", encoding="utf-8") as f:
    anime_list = json.load(f)

print(f"Total anime loaded: {len(anime_list)}")
print("Finding top anime by genre...")

# Group anime by genre with rating filter
genre_top = {}
skipped = 0
added = 0

for anime in anime_list:
    # Skip if no rating or low rating
    try:
        rating = float(anime.get("rating", 0) or 0)
        if rating < 7.5:
            skipped += 1
            continue
    except:
        skipped += 1
        continue

    # Skip if no episodes or single episode
    try:
        episodes = int(anime.get("episodes", 0) or 0)
        if episodes < 2:
            skipped += 1
            continue
    except:
        pass

    # Add to each genre it belongs to
    genres = anime.get("genres", [])
    if not genres:
        skipped += 1
        continue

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
        added += 1

print(f"Added: {added} | Skipped: {skipped}")

# Sort each genre by rating and keep top 50
for genre in genre_top:
    genre_top[genre] = sorted(
        genre_top[genre],
        key=lambda x: x["rating"],
        reverse=True
    )[:50]

# Make sure data folder exists
os.makedirs("data", exist_ok=True)

# Save to file
with open("data/top_anime_by_genre.json", "w", encoding="utf-8") as f:
    json.dump(genre_top, f, ensure_ascii=False, indent=2)

print(f"\n✅ Done! Found top anime for {len(genre_top)} genres!")
print("\nTop genres found:")
for genre, anime in sorted(genre_top.items(), key=lambda x: len(x[1]), reverse=True)[:10]:
    print(f"  {genre}: {len(anime)} anime")