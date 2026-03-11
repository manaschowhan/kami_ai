"""
⛩️ KamiAI — Start Script
Runs both the web app and Discord bot in parallel
"""
import subprocess
import sys
import os

def main():
    port = os.getenv("PORT", "8080")

    print(f"⛩️  Starting KamiAI on port {port}...")

    # Start web app
    web = subprocess.Popen([
        sys.executable, "-m", "uvicorn",
        "interfaces.web_app:app",
        "--host", "0.0.0.0",
        "--port", port
    ])

    # Start Discord bot
    bot = subprocess.Popen([
        sys.executable, "interfaces/discord_bot.py"
    ])

    print(f"✅ Web running on port {port}")
    print(f"✅ Discord bot starting...")

    try:
        web.wait()
        bot.wait()
    except KeyboardInterrupt:
        web.terminate()
        bot.terminate()

if __name__ == "__main__":
    main()