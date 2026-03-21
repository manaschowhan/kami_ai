# ⛩️ KamiAI — Progress Tracker

## ✅ COMPLETED PHASES

### Phase 1 — Core Database & AI
- Built local anime/manga database (162,266 entries)
- FAISS vector search + sentence embeddings
- Groq LLaMA 3.3 70B integration
- Multi-language support: English, Hindi, Bengali, Japanese

### Phase 2 — Web UI
- FastAPI + uvicorn backend
- Chat interface with message formatting
- Session-based chat history

### Phase 3 — Charts & Analytics
- Chart.js integration
- Dynamic chart generation (bar, pie, line, compare)
- Genre distribution, top rated, studios, seasonal trends

### Phase 4 — Discord Bot
- discord.py bot with k! prefix commands
- Natural chat mode in #kami-ai channel
- All core commands: k!anime, k!manga, k!recommend, k!top, k!schedule, k!ask, k!help

### Phase 5 — Google Search + Jikan
- Google Custom Search API for recent news
- Jikan (MAL) API fallback for live data
- Smart context building

### Phase 6 — AniList + Schedule
- AniList GraphQL API integration
- Today's airing schedule (k!schedule)
- Season detection, trending anime

### Phase 7 — Dashboard & OAuth
- Discord OAuth2 login
- Per-server bot configuration dashboard
- Server language, chat channel, welcome message settings

### Phase 8 — Admin Panel
- Admin-only panel with full controls
- Blacklist words/users
- Maintenance mode
- VIP users
- Announcements
- Usage graphs (hourly, daily, language breakdown)

### Phase 9 — Rate Limiting & Security
- Web rate limiter (10 req/30s per IP)
- Discord rate limiter (10 msg/30s per user)
- Input validation, message length limits

### Phase 10 — Advanced Admin Tools
- Broadcast system (admin sends to all servers)
- Server ban system
- Bot stats dashboard
- Active users tracking
- Chat logs

### Phase 11 — Config Persistence
- All configs saved to JSON files
- Server configs, blacklist, announcements, VIP, maintenance persist across restarts

### Phase 12 — PWA
- manifest.json, service worker
- Offline page
- Installable as mobile app

### Phase 13 — Security Hardening
- CORS protection
- Cookie-based sessions (httponly)
- Admin ID verification

### Phase 15 — AniList Full Integration
- k!trending, k!season, k!character, k!upcoming
- Trending/season detection in free chat

### Phase 16 — Jikan Full Integration
- k!news, k!voice
- Anime news from MyAnimeList

### Phase 17 — MangaDex Integration
- k!chapters (latest chapters)
- k!chapters <manga> (specific manga)

### Phase 18 — Crunchyroll RSS
- k!new (latest Crunchyroll episodes)

### Phase 19 — YouTube Trailers
- k!trailer <anime> via Google Custom Search

### Phase 20 — Landing Page
- Full animated landing page (landing.html)
- Interactive cursor, particle effects, magnetic buttons
- 3D card tilt, spotlight effects

### Phase 21 — Watchlist
- Per-user watchlist (50 anime max)
- k!watchlist add/remove/clear/show

### Phase 22 — Support System
- Support ticket form on landing page
- Tickets saved to support_tickets.json
- Owner DM via Discord bot API
- Admin support ticket panel (open/close)

### Phase 23 — Landing Page Animations
- Custom cursor (orange dot + glow ring)
- Particle burst on click
- Magnetic CTA buttons
- Feature block spotlight
- Stat hover glow effects

### Phase 24 — Database Removal (API-only)
- ✅ Removed: torch, faiss, sentence-transformers, pickle, numpy
- ✅ Removed: 162K local database (8.7GB → ~200MB image)
- ✅ Replaced: k!anime/k!manga now use AniList search API
- ✅ Replaced: k!top now uses AniList top scored
- ✅ Replaced: k!recommend now uses AniList genre filter
- ✅ config.py cleaned of all database paths
- ✅ All false "162,266 entries" references removed from UI

### Phase 25 — Railway Hosting
- ✅ GitHub repo: https://github.com/manaschowhan/kami_ai
- ✅ Railway project: web-production-b567c.up.railway.app
- ✅ All env vars set in Railway Variables
- ✅ Web app running (uvicorn on Railway)
- ✅ Dockerfile + railway.json + Procfile configured

### Phase 26 — Security Hardening + Performance
- ✅ Discord OAuth access_token no longer written to disk (sessions.json is now safe)
- ✅ CORS no longer falls back to wildcard "*" — defaults to same-origin
- ✅ Rate limiter keyed on client IP only (was using user-supplied session_id)
- ✅ Discord bot auto-restarts on crash with exponential backoff (was silently dying)
- ✅ ask_groq / casual_response use asyncio.to_thread() — event loop no longer blocked
- ✅ is_likely_english() fast pre-check skips LLM language detection for ~90% of messages
- ✅ build_context() uses asyncio.gather() for parallel AniList + Google calls
- ✅ warnings and tickets served from in-memory cache (no per-request disk reads)
- ✅ Chat history evicts oldest session at insertion time (bounded memory)
- ✅ @everyone / @here sanitized in admin broadcast endpoint
- ✅ All print() replaced with Python logging module
- ✅ Regenerated all API keys after .env was exposed in git history

---

## 🔴 URGENT — DO IMMEDIATELY
All keys were exposed via .env pushed to GitHub. Regenerate ALL if not done:

| Key | Where to regenerate |
|-----|-------------------|
| DISCORD_TOKEN | discord.com/developers → Bot → Reset Token |
| DISCORD_CLIENT_SECRET | discord.com/developers → OAuth2 → Reset Secret |
| GROQ_API_KEY | console.groq.com → API Keys |
| GOOGLE_API_KEY | console.cloud.google.com → Credentials |

After regenerating → update all in Railway Variables.

Also set in Railway Variables:
```
ALLOWED_ORIGINS=https://web-production-b567c.up.railway.app
OWNER_DISCORD_ID=<your discord user id>
```

---

## 📋 PENDING / NEXT PHASES

### Phase 27 — Full Live Testing
- [ ] Test web chat at live URL
- [ ] Test Discord bot all commands
- [ ] Test OAuth login + dashboard
- [ ] Test admin panel
- [ ] Test support tickets

### Phase 28 — Custom Domain (optional)
- [ ] Buy domain
- [ ] Add to Railway → Custom Domain
- [ ] Update DISCORD_REDIRECT_URI

### Phase 29 — Bot Invite Page (optional)
- [ ] Public bot invite link
- [ ] Bot listing on top.gg

---

## 🗂️ FILE STRUCTURE
```
anime_ai/
├── config.py              ← env vars only, no database paths
├── start.py               ← runs web + bot in parallel, bot auto-restarts
├── Procfile               ← web: python start.py
├── railway.json           ← startCommand: python start.py
├── Dockerfile             ← python:3.11-slim, no torch
├── requirements.txt       ← slim, ~200MB image
├── .env                   ← LOCAL ONLY, never push!
├── .gitignore             ← includes .env
├── core/
│   ├── ai.py              ← Groq AI, async wrappers, fast English detection
│   └── anilist.py         ← AniList/Jikan/MangaDex, parallel context building
├── interfaces/
│   ├── web_app.py         ← FastAPI, security hardened, non-blocking
│   └── discord_bot.py     ← API-only, no FAISS
└── static/
    ├── landing.html       ← animated landing page
    ├── index.html         ← chat UI
    ├── dashboard.html     ← server config
    └── admin.html         ← admin panel
```

## 🌐 LIVE URLS
- Web: https://web-production-b567c.up.railway.app
- Chat: https://web-production-b567c.up.railway.app/chat
- Dashboard: https://web-production-b567c.up.railway.app/dashboard
- Admin: https://web-production-b567c.up.railway.app/admin
- GitHub: https://github.com/manaschowhan/kami_ai