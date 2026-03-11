"""
⛩️ KamiAI — Start Script
"""
import subprocess
import sys
import os

port = os.environ.get("PORT", "8000")

print(f"⛩️  Starting KamiAI on port {port}")

# Start Discord bot as background process
subprocess.Popen([sys.executable, "interfaces/discord_bot.py"])
print("✅ Discord bot started")

# Start web — blocking, Railway tracks this process
subprocess.run([
    sys.executable, "-m", "uvicorn",
    "interfaces.web_app:app",
    "--host", "0.0.0.0",
    "--port", str(port)
])