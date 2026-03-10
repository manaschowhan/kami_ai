import os
from dotenv import load_dotenv

load_dotenv()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

GROQ_API_KEY          = os.getenv("GROQ_API_KEY", "")
GOOGLE_API_KEY        = os.getenv("GOOGLE_API_KEY", "")
GOOGLE_CX             = os.getenv("GOOGLE_CX", "")
DISCORD_TOKEN         = os.getenv("DISCORD_TOKEN", "")
DISCORD_CLIENT_ID     = os.getenv("DISCORD_CLIENT_ID", "")
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
DISCORD_REDIRECT_URI  = os.getenv("DISCORD_REDIRECT_URI", "http://localhost:8000/auth/callback")

_admin_ids_str = os.getenv("ADMIN_IDS", "512668672297533451,...")
ADMIN_IDS      = [x.strip() for x in _admin_ids_str.split(",") if x.strip()]

GROQ_MODEL   = "llama-3.3-70b-versatile"
APP_NAME     = "KamiAI"
APP_VERSION  = "1.0.0"
CHAT_CHANNEL = "kami-ai"
