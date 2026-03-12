"""
⛩️ KamiAI — Start Script
Runs Discord bot in a background thread and uvicorn as the main process.
"""
import threading
import os
import sys

port = int(os.environ.get("PORT", 8080))

print(f"⛩️  Starting KamiAI on port {port}")

def run_discord_bot():
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "discord_bot",
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "interfaces", "discord_bot.py")
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as e:
        print(f"⚠️  Discord bot error: {e}")

bot_thread = threading.Thread(target=run_discord_bot, daemon=True)
bot_thread.start()
print("✅ Discord bot thread started")

import uvicorn
uvicorn.run(
    "interfaces.web_app:app",
    host="0.0.0.0",
    port=port,
    log_level="info"
)
