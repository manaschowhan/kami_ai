"""
⛩️ KamiAI — Start Script
"""
import subprocess
import sys
import os

port = int(os.environ.get("PORT", 8080))

print(f"⛩️  Starting KamiAI on port {port}")

# Start Discord bot in background
subprocess.Popen(
    [sys.executable, "interfaces/discord_bot.py"],
    stdout=sys.stdout,
    stderr=sys.stderr,
)

print("✅ Discord bot started")

# Start web server (main process for Railway)
subprocess.run(
    [
        sys.executable,
        "-m",
        "uvicorn",
        "interfaces.web_app:app",
        "--host",
        "0.0.0.0",
        "--port",
        str(port),
    ]
)