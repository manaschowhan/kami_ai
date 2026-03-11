"""
⛩️ KamiAI — Start Script
"""
import subprocess
import sys
import os
import threading

def run_bot():
    subprocess.run([sys.executable, "interfaces/discord_bot.py"])

def main():
    port = os.environ.get("PORT", "8080")

    # Start Discord bot in background thread
    bot_thread = threading.Thread(target=run_bot, daemon=True)
    bot_thread.start()
    print(f"✅ Discord bot thread started")

    # Start web app in foreground (Railway needs this as main process)
    print(f"✅ Starting web on port {port}")
    os.execv(sys.executable, [
        sys.executable, "-m", "uvicorn",
        "interfaces.web_app:app",
        "--host", "0.0.0.0",
        "--port", port
    ])

if __name__ == "__main__":
    main()