"""
⛩️ KamiAI — Start Script
Runs Discord bot as a background subprocess and uvicorn as the main process.
Port: reads from PORT env var, defaults to 8080 (Railway standard).

Fixes applied:
  - Bot auto-restarts on crash (was silently dying before)
  - Restart delay with backoff to avoid hammering on persistent failures
"""
import subprocess
import sys
import os
import time
import threading

port = int(os.environ.get("PORT", 8080))

print(f"⛩️  Starting KamiAI on port {port}")


def run_discord_bot():
    """Run the Discord bot, restarting automatically on crash."""
    bot_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "interfaces", "discord_bot.py")
    restart_delay = 5   # seconds — starts low
    max_delay     = 120 # cap at 2 minutes between restarts

    while True:
        start_time = time.time()
        try:
            print("⛩️  Starting Discord bot process…")
            subprocess.run([sys.executable, bot_path], check=True)
            # check=True raises CalledProcessError on non-zero exit
            print("⚠️  Discord bot exited cleanly (exit 0). Restarting…")
        except subprocess.CalledProcessError as e:
            uptime = time.time() - start_time
            print(f"⚠️  Discord bot crashed (exit {e.returncode}) after {uptime:.0f}s. Restarting in {restart_delay}s…")
        except Exception as e:
            uptime = time.time() - start_time
            print(f"⚠️  Discord bot error after {uptime:.0f}s: {e}. Restarting in {restart_delay}s…")

        time.sleep(restart_delay)

        # Exponential backoff — if it crashed quickly, wait longer next time
        uptime = time.time() - start_time - restart_delay
        if uptime < 30:
            restart_delay = min(restart_delay * 2, max_delay)
        else:
            # Ran for a while — reset delay
            restart_delay = 5


bot_thread = threading.Thread(target=run_discord_bot, daemon=True)
bot_thread.start()
print("✅ Discord bot monitor started")

import uvicorn
uvicorn.run(
    "interfaces.web_app:app",
    host="0.0.0.0",
    port=port,
    log_level="info"
)