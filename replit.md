# KamiAI — Anime & Manga Chatbot

## Overview
KamiAI is a FastAPI-based anime and manga chatbot powered by Groq's LLM (llama-3.3-70b-versatile). It integrates with AniList and Jikan APIs for anime/manga data, supports Discord OAuth login, and optionally runs a Discord bot.

## Architecture
- **Backend/Frontend**: FastAPI (serves both API and static HTML pages)
- **AI**: Groq API (`llama-3.3-70b-versatile`)
- **Anime Data**: AniList GraphQL API + Jikan REST API (MyAnimeList)
- **Search**: Google Custom Search API (optional)
- **Auth**: Discord OAuth2

## Project Structure
```
interfaces/
  web_app.py       # Main FastAPI app (serves on port 5000)
  discord_bot.py   # Discord bot (optional background process)
  chatbot.py       # Standalone chatbot interface
static/
  landing.html     # Landing page (/)
  index.html       # Chat page (/chat)
  dashboard.html   # User dashboard (/dashboard)
  admin.html       # Admin panel (/admin)
data/              # JSON data files (server configs, blacklists, etc.)
config.py          # Loads environment variables
start.py           # Railway/Procfile start script (runs both bot + web)
requirements.txt   # Python dependencies
```

## Environment Variables / Secrets
- `GROQ_API_KEY` — Required. Get from console.groq.com
- `GOOGLE_API_KEY` — Optional. For Google Search integration
- `GOOGLE_CX` — Optional. Google Custom Search engine ID
- `DISCORD_TOKEN` — Optional. For Discord bot
- `DISCORD_CLIENT_ID` — Optional. For Discord OAuth
- `DISCORD_CLIENT_SECRET` — Optional. For Discord OAuth
- `DISCORD_REDIRECT_URI` — Optional. OAuth callback URL
- `ADMIN_IDS` — Optional. Comma-separated Discord user IDs for admin access

## Running
- **Workflow**: `uvicorn interfaces.web_app:app --host 0.0.0.0 --port 5000`
- **Port**: 5000

## Deployment
- Target: VM (always-on, maintains in-memory session state)
- Run: `uvicorn interfaces.web_app:app --host 0.0.0.0 --port 5000`
