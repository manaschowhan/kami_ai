"""
⛩️ KamiAI — Start Script
Runs Discord bot as a background subprocess and uvicorn as the main process.
Port: reads from PORT env var, defaults to 8080 (Railway standard).
"""
import subprocess
import sys
import os
import threading

port = int(os.environ.get("PORT", 8080))

print(f"⛩️  Starting KamiAI on port {port}")

def run_discord_bot():
    try:
        bot_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "interfaces", "discord_bot.py")
        subprocess.run([sys.executable, bot_path], check=True)
    except Exception as e:
        print(f"⚠️  Discord bot exited: {e}")

bot_thread = threading.Thread(target=run_discord_bot, daemon=True)
bot_thread.start()
print("✅ Discord bot started")

import uvicorn
uvicorn.run(
    "interfaces.web_app:app",
    host="0.0.0.0",
    port=port,
    log_level="info"
)
