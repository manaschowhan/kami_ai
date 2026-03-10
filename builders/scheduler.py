import schedule
import time
import subprocess
import sys
import os

def run_update():
    print("🔄 Running weekly KamiAI update...")
    subprocess.run([sys.executable, 
                   os.path.join(os.path.dirname(__file__), "auto_update.py")])
    print("✅ Update complete!")

# Schedule weekly update every Sunday at 3 AM
schedule.every().sunday.at("03:00").do(run_update)

# Also run immediately on startup
print("⛩️  KamiAI Auto-Updater Scheduler Started!")
print("📅 Updates scheduled every Sunday at 3:00 AM")
print("🔄 Running initial update now...")
run_update()

while True:
    schedule.run_pending()
    time.sleep(3600)  # Check every hour