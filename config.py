import os
import pickle
from dotenv import load_dotenv

# Load .env file if running locally
load_dotenv()

# Base directory (anime_ai folder)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ── API Keys (from environment variables) ──
GROQ_API_KEY          = os.getenv("GROQ_API_KEY", "")
GOOGLE_API_KEY        = os.getenv("GOOGLE_API_KEY", "")
GOOGLE_CX             = os.getenv("GOOGLE_CX", "")
DISCORD_TOKEN         = os.getenv("DISCORD_TOKEN", "")
DISCORD_CLIENT_ID     = os.getenv("DISCORD_CLIENT_ID", "")
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
DISCORD_REDIRECT_URI  = os.getenv("DISCORD_REDIRECT_URI", "http://localhost:8000/auth/callback")

# ── Admin IDs ──
_admin_ids_str = os.getenv("ADMIN_IDS", "512668672297533451,327259964336898049,859664824492097556,747172686257455136,1102724159760519258")
ADMIN_IDS      = [x.strip() for x in _admin_ids_str.split(",") if x.strip()]

# ── Database Paths ──
ANIME_DATA_PATH  = os.path.join(BASE_DIR, "data", "anime_data.json")
MANGA_DATA_PATH  = os.path.join(BASE_DIR, "data", "manga_data.json")
EMBEDDINGS_PATH  = os.path.join(BASE_DIR, "data", "embeddings.npy")
FAISS_INDEX_PATH = os.path.join(BASE_DIR, "data", "faiss_index.bin")
DOCUMENTS_PATH   = os.path.join(BASE_DIR, "data", "documents.pkl")
TOP_ANIME_PATH   = os.path.join(BASE_DIR, "data", "top_anime_by_genre.json")

# ── Model Settings ──
EMBEDDING_MODEL = "all-MiniLM-L6-v2"
GROQ_MODEL      = "llama-3.3-70b-versatile"

# ── Search Settings ──
TOP_K_SPECIFIC  = 5
TOP_K_RECOMMEND = 15
MIN_RATING      = 7.5
MIN_EPISODES    = 2

# ── App Settings ──
APP_NAME    = "KamiAI"
APP_VERSION = "1.0.0"

# ── Auto count total entries ──
try:
    with open(DOCUMENTS_PATH, "rb") as f:
        docs = pickle.load(f)
    TOTAL_ENTRIES = len(docs)
except:
    TOTAL_ENTRIES = 0
