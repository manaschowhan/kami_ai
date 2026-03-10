# ⛩️ KamiAI — Progress Tracker

## 🗓️ Last Updated: Session 5

---

## ✅ COMPLETED PHASES

### Phase 1 — Database & Core AI
- [x] 162,266 anime/manga entries scraped
- [x] FAISS vector search index built
- [x] SentenceTransformer embeddings (all-MiniLM-L6-v2)
- [x] Groq LLM integration (llama-3.3-70b-versatile)
- [x] Smart search (FAISS + Jikan + Google Custom Search)
- [x] Genre-based recommendations (25 genres)
- [x] Top anime by genre preloaded

### Phase 2 — Web UI (index.html)
- [x] Beautiful dark anime-themed UI
- [x] Floating particle background
- [x] Animated header with rainbow shimmer
- [x] Chat bubbles with formatted responses
- [x] Colored numbered lists & bullet points
- [x] Suggestion chips (8 quick prompts)
- [x] Typing indicator (bouncing dots)
- [x] Anime cover image cards
- [x] Chart.js data visualizations
  - Bar, Line, Pie/Doughnut, Compare charts
  - Top rated, Genre distribution, Studios, Yearly trends
- [x] AniList schedule card with cover images
- [x] Mobile responsive (768px, 480px breakpoints)
- [x] Discord Login button in header
- [x] Shows avatar + username when logged in
- [x] Admin button visible to admins only

### Phase 3 — Discord Bot
- [x] Discord.py bot with command prefix `k!`
- [x] Commands: k!anime, k!manga, k!ask, k!recommend, k!top, k!schedule
- [x] Free chat in #kami-ai channel (natural conversation)
- [x] Schedule detection in free chat
- [x] Rich embeds with thumbnails
- [x] Chat history per user (last 6 messages)
- [x] Rate limiting (5 msg/15s, 30s cooldown) — spam protection
- [x] User profiles (name, msg count, fav genres, recent topics)
- [x] Improved personality — uses username, never repeats responses
- [x] Memory expanded to 20 messages per user
- [x] RAM fix — anime_data.json NOT loaded in bot (saves ~300MB)
- [x] Groq queue system — stays under 30 req/min free tier limit
- [x] API fallback system — graceful messages when APIs are down
- [x] API status tracker (Groq, AniList, Jikan, Google)

### Phase 4 — Language Support
- [x] 4 languages supported: English, Hindi, Bengali, Japanese
- [x] Auto language detection via Groq
- [x] Casual Hinglish responses (yaar, bhai, arre)
- [x] Casual Bengali responses
- [x] Casual Japanese responses (yabai, sugoi, kawaii)
- [x] All other languages default to English

### Phase 5 — AniList Schedule
- [x] Replaced Jikan schedule with AniList GraphQL API
- [x] Accurate airing times (JST based)
- [x] Episode numbers, ratings, cover images
- [x] AniList links per anime
- [x] Adult content filtered out
- [x] Works in both Discord (k!schedule) and web chat
- [x] Schedule keyword detection in free Discord chat

### Phase 6 — Google Custom Search
- [x] Google Custom Search API integrated
- [x] 20 anime/manga sites indexed
- [x] Used as fallback when FAISS context is weak
- [x] Used for recent/news queries automatically

### Phase 7 — Dashboard & Admin Panel
- [x] Discord OAuth2 login (identify + guilds scope)
- [x] Session management (HTTPOnly cookies)
- [x] /dashboard — Bot Config page
  - Server selector (shows servers where user is admin)
  - Enable/disable commands per server
  - Set free chat channel name
  - Set welcome message (with {user} placeholder)
  - Set bot language preference
  - Ban servers from using bot
- [x] /admin — Admin Panel (admin IDs only)
  - Stats: total entries, sessions, users, logs
  - Blacklist words (blocks in web chat)
  - Blacklist users (by Discord ID)
  - Force database refresh button
  - Active users tracker
  - 🤖 Servers KamiAI is in (via bot token)
  - Recent chat logs (last 50)
  - Auto-refresh every 30 seconds
- [x] Multiple admins supported via ADMIN_IDS list
- [x] 🔧 Maintenance mode toggle (with custom message)
- [x] 📊 Bot statistics panel (messages, questions, uptime, top keywords)
- [x] 📢 Announcements system (post/delete with timestamp)
- [x] ⭐ VIP users system (add trusted users with notes)

---

## 🔧 CURRENT FILE STRUCTURE

```
anime_ai/
├── config.py                  ← All settings & API keys
├── data/
│   ├── anime_data.json        ← 162,266 entries
│   ├── faiss_index.bin        ← Vector search index
│   ├── documents.pkl          ← Search documents
│   └── top_anime_by_genre.json
├── interfaces/
│   ├── web_app.py             ← FastAPI + all routes
│   └── discord_bot.py         ← Discord bot
└── static/
    ├── index.html             ← Main chat UI
    ├── dashboard.html         ← Bot config page
    └── admin.html             ← Admin panel
```

---

## 📋 NEXT STEPS (Planned)

### Phase 8 — Persist Config to File ✅
- [x] Save server_configs to data/server_configs.json
- [x] Save blacklist to data/blacklist.json
- [x] Save announcements to data/announcements.json
- [x] Save VIP users to data/vip_users.json
- [x] Save maintenance mode to data/maintenance.json
- [x] Load all files on startup automatically
- [x] Graceful fallback if files don't exist yet

### Phase 9 — Apply Config in Discord Bot ✅
- [x] Reads server_configs.json on every message (always fresh)
- [x] Server ban — bot ignores all messages if server is banned
- [x] Custom chat channel — bot listens to configured channel name
- [x] Custom welcome message — uses {user} placeholder
- [x] Language preference — server default language applied
- [x] Command toggles — each k! command checks if enabled
- [x] Blacklist users — banned users silently ignored
- [x] Blacklist words — flagged messages get warning reply

### Phase 10 — More Admin Tools ✅
- [x] Usage graphs (Chart.js) in admin panel
  - Messages per hour (bar chart)
  - Messages per day last 7 days (line chart)
  - Language breakdown (doughnut chart)
  - Top keywords searched
- [x] Broadcast message to all servers
  - Admin types message in panel
  - Discord bot picks it up within 5 minutes
  - Skips banned servers automatically
- [x] Ban / Unban server directly from admin panel
  - Enter Guild ID + reason
  - Instant effect on bot
- [x] Enhanced chat logs (now tracks date, hour, language)
- [x] Server configs viewer in admin panel

### Phase 11 — User Accounts & History
- [ ] Save chat history per Discord user
- [ ] User profile page (/profile)
- [ ] Favorite anime list per user
- [ ] Watch history tracking

### Phase 12 — PWA (Install on Phone) ✅
- [x] /manifest.json route (name, icons, theme color)
- [x] /sw.js service worker (caches pages, offline support)
- [x] /offline page (friendly offline message)
- [x] PWA meta tags in index.html
- [x] Apple touch icon support (iOS)
- [x] 📲 Install App button in header (appears automatically)
- [x] Installs on Android & iOS home screen

### Phase 13 — Rate Limiting & Security ✅
- [x] Rate limit Discord bot (5 msg/15s per user)
- [x] Rate limit web /chat (10 req/30s per IP)
- [x] CORS middleware added
- [x] Request size validation (max 500 chars)
- [x] Session ID sanitization
- [x] Groq API queue (safe under 30 req/min)
- [x] API fallback system
- [x] RAM optimisation
- [x] Privacy notice in web chat
- [x] .env.template created (secrets out of code)
- [x] requirements.txt created
- [ ] HTTPS (needs hosting — Phase 14)
- [ ] Move config.py secrets to .env (do before launch)

### Phase 14 — Oracle Cloud Hosting (Free Forever)
- [ ] Set up Oracle Cloud free tier instance
- [ ] Deploy web app + Discord bot together
- [ ] Custom domain setup
- [ ] SSL certificate (Let's Encrypt)
- [ ] Process manager (PM2 or systemd)
- [ ] Auto-restart on crash

### Phase 15 — AniList Full Integration ✅
- [x] k!trending — top 8 trending anime right now
- [x] k!season — current season anime with next ep dates
- [x] k!character — character info, image, birthday, appears in
- [x] k!upcoming — most anticipated unreleased anime
- [x] Trending detection in free Discord chat
- [x] Season detection in free Discord chat
- [x] /api/trending + /api/season web endpoints
- [x] Trending card strip on web UI homepage
- [x] Updated k!help with all new commands

### Phase 16 — Jikan Full Integration ✅
- [x] k!news — latest anime news with excerpts & links
- [x] k!voice — voice cast for any anime (Japanese VA)
- [x] News keyword detection in free Discord chat
- [x] /api/news web endpoint

### Phase 17 — MangaDex Integration ✅
- [x] k!chapters — latest manga chapter releases
- [x] k!chapters <manga> — chapters for specific manga
- [x] Chapter keyword detection in free Discord chat
- [x] /api/chapters web endpoint

### Phase 18 — Crunchyroll RSS ✅
- [x] k!new — latest Crunchyroll episode releases
- [x] New episode keyword detection in free Discord chat
- [x] /api/crunchyroll-new web endpoint
- [x] No API key needed (RSS feed)

### Phase 19 — YouTube Trailers ✅
- [x] k!trailer <anime> — finds & links official trailer
- [x] Uses Google Custom Search on YouTube
- [x] Falls back to YouTube search URL if no direct result

### Phase 21 — User Watchlist ✅
- [x] k!watchlist — view personal watchlist
- [x] k!watchlist add <anime> — add to watchlist (max 50)
- [x] k!watchlist remove <anime> — remove from watchlist
- [x] k!watchlist clear — clear all
- [x] Saved to data/watchlists.json (persists restarts)
- [x] /api/watchlist/{user_id} web endpoint

### Phase 20 — Anime News Network (FREE)
- [ ] k!news — industry news & announcements
- [ ] New season announcements
- [ ] Studio news & updates
- [ ] News feed section in web UI

### Phase 21 — User Accounts & Watchlist ✅
- [x] k!watchlist — full watchlist system (see above)
- [ ] User profile page /profile (after hosting)
- [ ] Favourite anime list on web UI (after hosting)
- [ ] Watch history tracking (after hosting)

### Phase 22 — PWA (Install on Phone)
- [ ] manifest.json
- [ ] Service worker
- [ ] Installable on Android/iOS home screen
- [ ] Offline fallback page

### Phase 23 — Polish & Launch
- [ ] Reset all API keys & tokens before launch
- [ ] Landing page / about page
- [ ] Add KamiAI to Discord bot listing sites (top.gg, discord.bots.gg)
- [ ] Invite link generator on dashboard
- [ ] Usage statistics page
- [ ] requirements.txt + .env template
- [ ] Dockerfile for easy deployment

---

## 🔑 CREDENTIALS (Reset before launch!)
- Groq API Key ✅
- Google API Key ✅
- Google CX ✅
- Discord Bot Token ✅
- Discord Client ID ✅
- Discord Client Secret ✅
- Admin IDs: 5 admins configured ✅

---

## 💡 TECH STACK
```
Backend:   FastAPI (Python)
AI:        Groq (llama-3.3-70b-versatile)
Search:    FAISS + SentenceTransformer
Schedule:  AniList GraphQL API
Images:    Jikan API (MyAnimeList)
Google:    Custom Search API
Discord:   discord.py
Frontend:  Vanilla HTML/CSS/JS
Charts:    Chart.js
Auth:      Discord OAuth2
Hosting:   Oracle Cloud (planned)

PLANNED ADDITIONS:
AniList:   Trending + Characters + Season
Jikan:     News + Voice Actors + Characters
MangaDex:  Latest chapters + Reading links
Crunchyroll RSS: New episode alerts (no key)
YouTube:   Trailers + OP/ED videos (free tier)
ANN:       Anime industry news feed
```