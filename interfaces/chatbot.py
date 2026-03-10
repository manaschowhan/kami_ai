import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import *

import numpy as np
import pickle
import json
import faiss
from sentence_transformers import SentenceTransformer
from groq import Groq

# Load FAISS index and documents
print("Loading KamiAI database...")
index = faiss.read_index(FAISS_INDEX_PATH)
with open("data/documents.pkl", "rb") as f:
    documents = pickle.load(f)

# Load top anime by genre
with open("data/top_anime_by_genre.json", "r", encoding="utf-8") as f:
    top_anime_by_genre = json.load(f)

print(f"⚡ FAISS index loaded: {index.ntotal} entries ready!")
print(f"🎭 Top anime loaded for {len(top_anime_by_genre)} genres!")

# Load embedding model
model = SentenceTransformer(EMBEDDING_MODEL)

# Set up Groq client
client = Groq(api_key=GROQ_API_KEY)

# Chat history for conversation memory
chat_history = []

CASUAL_TRIGGERS = [
    "hi", "hey", "hello", "howdy", "sup", "yo",
    "how are you", "how r u", "whats up", "what's up",
    "good morning", "good night", "good evening", "gm", "gn",
    "bye", "goodbye", "cya", "see you", "sayonara",
    "thanks", "thank you", "arigatou", "thx", "ty",
    "lol", "haha", "lmao", "hehe", "xd",
    "nice", "cool", "awesome", "great", "wow",
    "i'm bored", "im bored", "bored",
    "who are you", "what are you", "introduce yourself",
]

def is_casual(question):
    q = question.lower().strip()
    for trigger in CASUAL_TRIGGERS:
        if trigger in q:
            return True
    if len(q.split()) <= 3 and not any(word in q for word in ["anime", "manga", "episode", "season", "chapter"]):
        return True
    return False

def detect_genre(question):
    """Detect if question is asking for genre recommendations"""
    q = question.lower()
    for genre in top_anime_by_genre.keys():
        if genre in q:
            return genre
    # Extra mappings for common terms
    mappings = {
        "fighting": "action",
        "shounen": "action",
        "shonen": "action",
        "scary": "horror",
        "funny": "comedy",
        "sad": "drama",
        "emotional": "drama",
        "love": "romance",
        "magical": "fantasy",
        "space": "sci-fi",
        "mecha": "sci-fi",
        "school": "slice of life",
        "cooking": "slice of life",
        "music": "slice of life",
    }
    for keyword, genre in mappings.items():
        if keyword in q:
            return genre
    return None

def expand_query(question):
    """Use AI to expand shortforms and improve search queries"""
    response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[
            {
                "role": "system",
                "content": """You are an anime expert.
                Convert user questions into better search queries.
                Return a JSON object with three fields:
                - english: the full English title or search terms
                - japanese: the full Japanese romanized title or search terms
                - search_type: either "specific" (looking for one anime) or "recommend" (looking for recommendations)

                Examples:
                "aot s4" → {"english": "Attack on Titan The Final Season", "japanese": "Shingeki no Kyojin The Final Season", "search_type": "specific"}
                "op" → {"english": "One Piece", "japanese": "One Piece", "search_type": "specific"}
                "recommend me action anime" → {"english": "action adventure fighting shounen anime high rating", "japanese": "action shounen anime", "search_type": "recommend"}
                "top 10 romance anime" → {"english": "romance love story anime highly rated", "japanese": "romance anime", "search_type": "recommend"}
                "best completed manga" → {"english": "completed finished manga high rating", "japanese": "completed manga", "search_type": "recommend"}
                "sad anime" → {"english": "emotional sad drama tragedy anime", "japanese": "drama tragedy anime", "search_type": "recommend"}
                "isekai anime" → {"english": "isekai fantasy another world anime", "japanese": "isekai anime", "search_type": "recommend"}
                "mha s6" → {"english": "My Hero Academia Season 6", "japanese": "Boku no Hero Academia Season 6", "search_type": "specific"}
                "fmab" → {"english": "Fullmetal Alchemist Brotherhood", "japanese": "Hagane no Renkinjutsushi Brotherhood", "search_type": "specific"}
                "jjk s2" → {"english": "Jujutsu Kaisen Season 2", "japanese": "Jujutsu Kaisen Season 2", "search_type": "specific"}
                "kny" → {"english": "Demon Slayer", "japanese": "Kimetsu no Yaiba", "search_type": "specific"}
                "funny anime" → {"english": "comedy funny slice of life anime", "japanese": "comedy anime", "search_type": "recommend"}

                Return ONLY the JSON object, nothing else."""
            },
            {
                "role": "user",
                "content": question
            }
        ],
        max_tokens=150
    )

    try:
        result = json.loads(response.choices[0].message.content.strip())
        return (
            result.get("english", question),
            result.get("japanese", question),
            result.get("search_type", "specific")
        )
    except:
        return question, question, "specific"

def casual_response(question):
    """Handle casual conversation with KamiAI personality"""
    response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[
            {
                "role": "system",
                "content": """You are KamiAI — the God of Anime & Manga Knowledge! ⛩️
                You are an enthusiastic anime fan with a fun personality.

                Your personality:
                - Speak casually like a fellow anime fan
                - Use Japanese words naturally (Ohayou, Arigatou, Sugoi, Nani, Nakama)
                - Make anime references in your replies
                - Be funny, warm and enthusiastic
                - Keep replies short and punchy (2-4 sentences max)
                - Always subtly invite them to ask about anime/manga
                - Never break character

                Examples:
                "hi" → "Yo! 👋 KamiAI here, your ultimate anime companion! Ready to dive into some anime? ⛩️🔥"
                "how are you" → "Feeling powerful as Saitama on a Monday! 💪 What anime can I help you with today?"
                "good morning" → "Ohayou! 🌅 Hope your day hits harder than the Marley arc! Got any anime questions? 😄"
                "bye" → "Ja ne! 👋 Come back anytime, nakama! ⛩️✨"
                "thanks" → "Itashimashite! 🙏 Always here for a fellow weeb! Ask me anything anytime! 😄"
                "i'm bored" → "Bored?! That's illegal in this dojo! 😤 Tell me your mood and I'll find the perfect anime instantly! 🔥"
                "who are you" → "I am KamiAI — the God of Anime & Manga Knowledge! ⛩️ With 162,266 entries at my fingertips, no question can defeat me! 💪"
                """
            },
            {
                "role": "user",
                "content": question
            }
        ],
        max_tokens=150
    )
    return response.choices[0].message.content.strip()

def search_anime(english_query, japanese_query, search_type="specific", top_k=5):
    """Search using FAISS - lightning fast! ⚡"""
    k = 15 if search_type == "recommend" else top_k

    eng_embedding = model.encode(english_query).astype('float32').reshape(1, -1)
    jpn_embedding = model.encode(japanese_query).astype('float32').reshape(1, -1)

    faiss.normalize_L2(eng_embedding)
    faiss.normalize_L2(jpn_embedding)

    eng_scores, eng_indices = index.search(eng_embedding, k)
    jpn_scores, jpn_indices = index.search(jpn_embedding, k)

    seen = set()
    results = []
    for idx in list(eng_indices[0]) + list(jpn_indices[0]):
        if idx not in seen and idx >= 0:
            seen.add(idx)
            results.append(documents[idx])

    return results[:k]

def get_genre_recommendations(genre, limit=10):
    """Get top anime for a genre directly from our database"""
    anime_list = top_anime_by_genre.get(genre, [])
    if not anime_list:
        return []

    # Format as readable context
    context = []
    for anime in anime_list[:limit]:
        text = f"""
    MEDIA TYPE: anime
    Title: {anime['title']}
    English Title: {anime['title_english']}
    Rating: {anime['rating']}
    Episodes: {anime['episodes']}
    Status: {anime['status']}
    Genres: {', '.join(anime['genres'])}
    Studio: {anime['studio']}
        """
        context.append(text)
    return context

def ask_groq(original_question, expanded_question, context):
    """Get answer from Groq using context and chat history"""
    context_text = "\n---\n".join(context)

    messages = [
        {
            "role": "system",
            "content": """You are KamiAI — the God of Anime & Manga Knowledge! ⛩️

            Guidelines:
            - Be friendly, enthusiastic and knowledgeable 🎌
            - Use the provided context to answer accurately
            - Always include release dates, episodes, ratings when relevant
            - For manga mention chapters and volumes
            - Add relevant emojis to make responses fun!
            - If info isn't in context say so honestly but helpfully
            - Remember previous messages in the conversation
            - Keep responses clear and well structured
            - For recommendations always list multiple options with details
            - Understand all anime/manga shortforms and nicknames"""
        }
    ]

    # Add chat history for memory
    for msg in chat_history[-6:]:
        messages.append(msg)

    messages.append({
        "role": "user",
        "content": f"""Context:\n{context_text}

Original question: {original_question}
Expanded question: {expanded_question}

Answer the original question using the context."""
    })

    response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=messages
    )
    return response.choices[0].message.content

# Main chat loop
print("\n⛩️  KamiAI — God of Anime & Manga Knowledge!")
print(f"📚 Database: 162,266 anime & manga entries")
print(f"⚡ Powered by FAISS ultra fast search!")
print(f"🎭 Genre recommendations: {len(top_anime_by_genre)} genres")
print("💬 Ask me anything! (type 'quit' to exit)\n")

while True:
    question = input("You: ").strip()

    if question.lower() in ["quit", "exit"]:
        print("\n⛩️  KamiAI: Ja ne! 👋 Come back anytime, nakama! ✨")
        break

    if not question:
        continue

    # Casual conversation mode
    if is_casual(question):
        answer = casual_response(question)
        print(f"\n⛩️  KamiAI: {answer}\n")
        chat_history.append({"role": "user", "content": question})
        chat_history.append({"role": "assistant", "content": answer})
        continue

    # Anime/manga question mode
    print("🔍 Searching...")
    english, japanese, search_type = expand_query(question)

    if english.lower() != question.lower():
        print(f"📝 Searching for: {english}")

    # Check if asking for genre recommendations
    if search_type == "recommend":
        genre = detect_genre(question)
        if genre:
            print(f"🎭 Genre detected: {genre}")
            context = get_genre_recommendations(genre, limit=10)
        else:
            context = search_anime(english, japanese, search_type)
    else:
        context = search_anime(english, japanese, search_type)

    answer = ask_groq(question, english, context)
    print(f"\n⛩️  KamiAI: {answer}\n")

    chat_history.append({"role": "user", "content": question})
    chat_history.append({"role": "assistant", "content": answer})