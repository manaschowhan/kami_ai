"""
⛩️ KamiAI Discord Bot — Full Featured
Fixes applied:
  - get_guild_cfg() and is_user_blacklisted() now use in-memory cache (no per-message disk reads)
  - on_reaction_add and on_raw_reaction_add conflict resolved — raw handler only
  - walrus operator double save_json bug fixed in handle_levelup / add_xp
  - watchlist_cmd dead import removed — uses DATA_DIR directly
  - active_trivia key collision fixed — quiz uses separate dict active_quiz
  - trivia answer check moved fully into on_raw_reaction_add to avoid dual handler conflict
"""
import sys, os, json, time, asyncio, datetime, random, re, httpx
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import *

import discord
from discord.ext import commands, tasks

from core.ai import detect_and_translate, is_casual, detect_genre, ask_groq, casual_response
from core.anilist import (
    get_trending_anime, get_top_anime, get_genre_anime, get_current_season,
    get_todays_schedule, get_character_info, get_upcoming_anime, build_context,
    get_anime_news, get_voice_cast, get_latest_chapters, get_crunchyroll_episodes,
    get_youtube_trailer,
)

print("⛩️  KamiAI Bot starting…")

# ── Paths ─────────────────────────────────────────────────────────────────
BASE         = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR     = os.path.join(BASE, "data")
os.makedirs(DATA_DIR, exist_ok=True)

CONFIGS_FILE   = os.path.join(DATA_DIR, "server_configs.json")
BLACKLIST_FILE = os.path.join(DATA_DIR, "blacklist.json")
BROADCAST_FILE = os.path.join(DATA_DIR, "broadcast.json")
WATCHLIST_FILE = os.path.join(DATA_DIR, "watchlists.json")
XP_FILE        = os.path.join(DATA_DIR, "xp_data.json")
WARNS_FILE     = os.path.join(DATA_DIR, "warnings.json")
TICKETS_FILE   = os.path.join(DATA_DIR, "tickets.json")
RR_FILE        = os.path.join(DATA_DIR, "reaction_roles.json")

def load_json(path, default):
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return default

def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Save error {path}: {e}")

# ── FIX: In-memory config and blacklist cache (loaded once, not per message) ──
_configs_cache: dict = load_json(CONFIGS_FILE, {})
_blacklist_cache: dict = load_json(BLACKLIST_FILE, {"words": [], "users": []})
_config_last_reload: float = time.time()
_CACHE_TTL = 60  # reload from disk at most once per minute

def _maybe_reload_configs():
    global _configs_cache, _blacklist_cache, _config_last_reload
    now = time.time()
    if now - _config_last_reload > _CACHE_TTL:
        _configs_cache   = load_json(CONFIGS_FILE, {})
        _blacklist_cache = load_json(BLACKLIST_FILE, {"words": [], "users": []})
        _config_last_reload = now

def _invalidate_config_cache():
    """Call after writing configs so the cache is refreshed immediately."""
    global _config_last_reload
    _config_last_reload = 0

# ── Config helpers ─────────────────────────────────────────────────────────
def get_guild_cfg(gid):
    # FIX: reads from memory cache, not disk every call
    _maybe_reload_configs()
    return _configs_cache.get(str(gid), {})

def get_module(gid, module_key):
    return get_guild_cfg(gid).get("modules", {}).get(module_key, {})

def module_enabled(gid, module_key):
    return get_module(gid, module_key).get("enabled", False)

def get_prefix(gid):
    return get_guild_cfg(str(gid)).get("prefix", "k!")

def is_server_banned(gid):
    return get_guild_cfg(str(gid)).get("banned", False)

def is_user_blacklisted(uid):
    # FIX: reads from memory cache
    _maybe_reload_configs()
    return str(uid) in _blacklist_cache.get("users", [])

def get_chat_channel(gid):
    return get_guild_cfg(str(gid)).get("chat_channel", "kami-ai")

def get_lang(gid):
    return get_guild_cfg(str(gid)).get("language", "English")

# ── Rate limiting ──────────────────────────────────────────────────────────
rate_limits: dict = {}
chat_histories: dict = {}
profiles: dict = {}

def is_rate_limited(uid):
    now = time.time()
    uid = str(uid)
    hist = [t for t in rate_limits.get(uid, []) if now - t < 30]
    rate_limits[uid] = hist
    if len(hist) >= 10:
        return True, f"⏰ Too fast! Wait {int(30-(now-hist[0]))}s ⛩️"
    rate_limits[uid].append(now)
    return False, ""

# ── XP System ─────────────────────────────────────────────────────────────
xp_cooldowns: dict = {}

def get_xp_data():   return load_json(XP_FILE, {})
def save_xp_data(d): save_json(XP_FILE, d)

def xp_to_level(xp):
    level = 0
    while xp >= 100 * (level + 1) * 1.5:
        xp -= int(100 * (level + 1) * 1.5)
        level += 1
    return level

async def add_xp(guild, member, cfg):
    uid = str(member.id)
    gid = str(guild.id)
    now = time.time()
    cooldown = cfg.get("xp_cooldown", 60)
    key = f"{gid}:{uid}"
    if now - xp_cooldowns.get(key, 0) < cooldown:
        return
    xp_cooldowns[key] = now
    data = get_xp_data()
    if gid not in data: data[gid] = {}
    if uid not in data[gid]: data[gid][uid] = {"xp": 0, "level": 0}
    old_level = xp_to_level(data[gid][uid]["xp"])
    gain = random.randint(cfg.get("xp_min", 5), cfg.get("xp_max", 15))
    data[gid][uid]["xp"] += gain
    new_level = xp_to_level(data[gid][uid]["xp"])
    data[gid][uid]["level"] = new_level
    # FIX: single clean save — no walrus operator double-write
    save_xp_data(data)
    if new_level > old_level:
        await handle_levelup(guild, member, new_level, cfg, data)

async def handle_levelup(guild, member, level, cfg, data=None):
    ch_name = cfg.get("announce_channel", "")
    ch = discord.utils.get(guild.text_channels, name=ch_name.lstrip("#")) if ch_name else guild.system_channel
    if ch:
        embed = discord.Embed(
            title="⭐ Level Up!",
            description=f"**{member.display_name}** reached **Level {level}**! ⛩️",
            color=0xFFD700
        )
        await ch.send(embed=embed)

    for reward in cfg.get("rewards", []):
        if reward.get("level") == level:
            role = discord.utils.get(guild.roles, name=reward["role"])
            if role and role not in member.roles:
                try:
                    await member.add_roles(role, reason=f"XP Level {level}")
                except Exception:
                    pass

# ── Auto Mod ───────────────────────────────────────────────────────────────
spam_tracker: dict = {}

async def run_automod(message, cfg):
    if not cfg.get("enabled"): return False
    content = message.content
    uid = str(message.author.id)
    now = time.time()

    if cfg.get("spam"):
        if uid not in spam_tracker: spam_tracker[uid] = []
        spam_tracker[uid] = [t for t in spam_tracker[uid] if now - t < 10]
        spam_tracker[uid].append(now)
        threshold = cfg.get("spam_threshold", 5)
        if len(spam_tracker[uid]) >= threshold:
            await punish(message, cfg, "spam")
            return True

    if cfg.get("caps") and len(content) > 10:
        if sum(1 for c in content if c.isupper()) / len(content) > 0.7:
            await punish(message, cfg, "excessive caps")
            return True

    if cfg.get("links") and re.search(r'https?://|discord\.gg/', content, re.I):
        await punish(message, cfg, "unauthorized link")
        return True

    if cfg.get("mentions") and len(message.mentions) >= 5:
        await punish(message, cfg, "mention spam")
        return True

    lc = content.lower()
    for word in cfg.get("banned_words", []):
        if word.lower() in lc:
            await punish(message, cfg, "banned word")
            return True

    return False

async def punish(message, cfg, reason):
    action = cfg.get("action", "delete")
    member = message.author
    try:
        await message.delete()
    except Exception:
        pass
    if action == "warn":
        warns = load_json(WARNS_FILE, {})
        gid = str(message.guild.id)
        uid = str(member.id)
        if gid not in warns: warns[gid] = {}
        if uid not in warns[gid]: warns[gid][uid] = []
        warns[gid][uid].append({"reason": reason, "time": datetime.datetime.now().isoformat()})
        save_json(WARNS_FILE, warns)
        try: await message.channel.send(f"⚠️ {member.mention} warned: {reason}", delete_after=5)
        except Exception: pass
    elif action == "mute":
        mute_role = discord.utils.get(message.guild.roles, name="Muted")
        if mute_role:
            try:
                await member.add_roles(mute_role)
                await asyncio.sleep(300)
                await member.remove_roles(mute_role)
            except Exception:
                pass
    elif action == "kick":
        try: await member.kick(reason=f"AutoMod: {reason}")
        except Exception: pass
    log_ch_name = cfg.get("log_channel", "")
    if log_ch_name:
        log_ch = discord.utils.get(message.guild.text_channels, name=log_ch_name.lstrip("#"))
        if log_ch:
            embed = discord.Embed(title="🛡️ AutoMod Action", color=0xFF2D55)
            embed.add_field(name="User",    value=f"{member} ({member.id})", inline=True)
            embed.add_field(name="Reason",  value=reason, inline=True)
            embed.add_field(name="Action",  value=action, inline=True)
            embed.add_field(name="Channel", value=message.channel.mention, inline=True)
            embed.timestamp = datetime.datetime.now()
            try: await log_ch.send(embed=embed)
            except Exception: pass

# ── Audit Logging ──────────────────────────────────────────────────────────
async def audit_log(guild, cfg, embed):
    if not cfg.get("enabled"): return
    ch_name = cfg.get("log_channel", "")
    if not ch_name: return
    ch = discord.utils.get(guild.text_channels, name=ch_name.lstrip("#"))
    if ch:
        try: await ch.send(embed=embed)
        except Exception: pass

# ── Ticket helpers ─────────────────────────────────────────────────────────
async def create_ticket(guild, member, cfg):
    tickets = load_json(TICKETS_FILE, {})
    gid = str(guild.id)
    uid = str(member.id)
    if gid not in tickets: tickets[gid] = {}

    open_count = sum(1 for t in tickets[gid].values() if t.get("owner") == uid and t.get("status") == "open")
    if open_count >= cfg.get("max_tickets", 1):
        return None, "You already have an open ticket!"

    cat_name = cfg.get("ticket_category", "Support Tickets")
    cat = discord.utils.get(guild.categories, name=cat_name)
    if not cat:
        try: cat = await guild.create_category(cat_name)
        except Exception: cat = None

    support_role = None
    role_name = cfg.get("support_role", "")
    if role_name:
        support_role = discord.utils.get(guild.roles, name=role_name)

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(read_messages=False),
        member: discord.PermissionOverwrite(read_messages=True, send_messages=True),
    }
    if support_role:
        overwrites[support_role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

    ticket_num = len(tickets[gid]) + 1
    ch_name = f"ticket-{ticket_num:04d}"
    try:
        ch = await guild.create_text_channel(ch_name, category=cat, overwrites=overwrites)
    except Exception as e:
        return None, f"Failed to create channel: {e}"

    ticket_id = str(ticket_num)
    tickets[gid][ticket_id] = {
        "owner":   uid,
        "channel": str(ch.id),
        "status":  "open",
        "created": datetime.datetime.now().isoformat()
    }
    save_json(TICKETS_FILE, tickets)

    embed = discord.Embed(
        title=f"🎟️ Ticket #{ticket_num}",
        description=cfg.get("ticket_open_msg", "Support will be with you shortly! ⛩️"),
        color=0xFF6B35
    )
    embed.add_field(name="Created by", value=member.mention, inline=True)
    embed.set_footer(text="React with 🔒 or type k!close to close this ticket")
    msg = await ch.send(embed=embed)
    await msg.add_reaction("🔒")
    return ch, None

async def close_ticket(channel, guild, closer, cfg):
    tickets = load_json(TICKETS_FILE, {})
    gid = str(guild.id)
    for tid, t in tickets.get(gid, {}).items():
        if t.get("channel") == str(channel.id) and t.get("status") == "open":
            t["status"]    = "closed"
            t["closed_by"] = str(closer.id)
            t["closed_at"] = datetime.datetime.now().isoformat()
            save_json(TICKETS_FILE, tickets)
            embed = discord.Embed(title="🔒 Ticket Closed", description=f"Closed by {closer.mention}", color=0x888888)
            await channel.send(embed=embed)
            await asyncio.sleep(5)
            try: await channel.delete()
            except Exception: pass
            return True
    return False

# ── Trivia ─────────────────────────────────────────────────────────────────
TRIVIA_Q = [
    {"q":"In which anime does the main character eat Titan flesh to gain powers?","a":"Attack on Titan","opts":["One Piece","Attack on Titan","Naruto","Bleach"]},
    {"q":"What is the name of the Demon Slayer Corps secret organization?","a":"Twelve Kizuki","opts":["Hashira","Twelve Kizuki","Demon Arts","Blood Demon Arts"]},
    {"q":"Which studio animated Spirited Away?","a":"Studio Ghibli","opts":["Bones","MAPPA","Studio Ghibli","Kyoto Animation"]},
    {"q":"What anime features the Nen power system?","a":"Hunter x Hunter","opts":["Naruto","Hunter x Hunter","Bleach","One Piece"]},
    {"q":"What is Goku's home planet?","a":"Planet Vegeta","opts":["Earth","Namek","Planet Vegeta","Frieza's Planet"]},
    {"q":"Which anime is set in the world of Alchemy?","a":"Fullmetal Alchemist","opts":["Black Clover","Fullmetal Alchemist","Soul Eater","Blue Exorcist"]},
    {"q":"Who is the creator of One Piece?","a":"Eiichiro Oda","opts":["Masashi Kishimoto","Tite Kubo","Eiichiro Oda","Akira Toriyama"]},
    {"q":"What power does Light Yagami gain in Death Note?","a":"A book that kills anyone whose name is written in it","opts":["Time travel","Mind control","A book that kills anyone whose name is written in it","Invisibility"]},
    {"q":"Which anime features the Joestar family?","a":"JoJo's Bizarre Adventure","opts":["Berserk","Vagabond","JoJo's Bizarre Adventure","Kingdom"]},
    {"q":"What is the name of Naruto's signature technique?","a":"Rasengan","opts":["Chidori","Rasengan","Kamui","Amaterasu"]},
]

# FIX: Separate dicts for trivia and quiz — no key collision
active_trivia: dict = {}   # keyed by gid — multiple choice trivia
active_quiz:   dict = {}   # keyed by gid — character quiz

# ── Hangman ────────────────────────────────────────────────────────────────
HANGMAN_WORDS = [
    "demon slayer","one piece","naruto","bleach","jujutsu kaisen","attack on titan",
    "fullmetal alchemist","hunter x hunter","death note","dragon ball","sword art online",
    "re zero","overlord","black clover","my hero academia","tokyo ghoul","fairy tail"
]
active_hangman: dict = {}

# ── Bot setup ──────────────────────────────────────────────────────────────
intents = discord.Intents.all()
bot = commands.Bot(
    command_prefix=lambda b, m: get_prefix(m.guild.id) if m.guild else "k!",
    intents=intents,
    help_command=None
)

# ── Events ─────────────────────────────────────────────────────────────────
@bot.event
async def on_ready():
    print(f"\n⛩️  KamiAI is ONLINE! Logged in as {bot.user.name}")
    await bot.change_presence(
        activity=discord.Activity(type=discord.ActivityType.watching, name="anime & your server ⛩️")
    )
    broadcast_checker.start()
    stats_updater.start()
    daily_tips.start()
    yt_checker.start()

@bot.event
async def on_member_join(member):
    gid = str(member.guild.id)
    if is_server_banned(gid): return

    wcfg = get_module(gid, "welcome")
    if wcfg.get("enabled") and wcfg.get("welcome_enabled"):
        ch_name = wcfg.get("welcome_channel", "")
        ch = discord.utils.get(member.guild.text_channels, name=ch_name.lstrip("#")) or member.guild.system_channel
        if ch:
            msg = wcfg.get("welcome_msg", "Welcome {user} to {server}! ⛩️")
            msg = msg.replace("{user}", member.mention).replace("{server}", member.guild.name).replace("{count}", str(member.guild.member_count))
            embed = discord.Embed(description=msg, color=0xFF6B35)
            embed.set_thumbnail(url=member.display_avatar.url)
            await ch.send(embed=embed)

    if wcfg.get("auto_role_enabled") and wcfg.get("auto_role"):
        role = discord.utils.get(member.guild.roles, name=wcfg["auto_role"])
        if role:
            try: await member.add_roles(role)
            except Exception: pass

    lcfg = get_module(gid, "logging")
    if lcfg.get("log_joins"):
        embed = discord.Embed(title="📥 Member Joined", description=f"{member.mention} ({member.id})", color=0x39FF14)
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(name="Account Age", value=str(datetime.datetime.now() - member.created_at).split('.')[0])
        embed.timestamp = datetime.datetime.now()
        await audit_log(member.guild, lcfg, embed)

@bot.event
async def on_member_remove(member):
    gid = str(member.guild.id)
    wcfg = get_module(gid, "welcome")
    if wcfg.get("enabled") and wcfg.get("leave_enabled"):
        ch_name = wcfg.get("leave_channel", "")
        ch = discord.utils.get(member.guild.text_channels, name=ch_name.lstrip("#")) or member.guild.system_channel
        if ch:
            msg = wcfg.get("leave_msg", "{user} has left. 👋")
            msg = msg.replace("{user}", str(member)).replace("{server}", member.guild.name)
            await ch.send(msg)
    lcfg = get_module(gid, "logging")
    if lcfg.get("log_joins"):
        embed = discord.Embed(title="📤 Member Left", description=f"{member} ({member.id})", color=0xFF2D55)
        embed.timestamp = datetime.datetime.now()
        await audit_log(member.guild, lcfg, embed)

@bot.event
async def on_message_delete(message):
    if message.author.bot or not message.guild: return
    lcfg = get_module(str(message.guild.id), "logging")
    if lcfg.get("log_messages"):
        embed = discord.Embed(title="🗑️ Message Deleted", color=0xFF6B35)
        embed.add_field(name="Author",  value=f"{message.author} ({message.author.id})", inline=True)
        embed.add_field(name="Channel", value=message.channel.mention, inline=True)
        embed.add_field(name="Content", value=message.content[:1000] or "*(empty)*", inline=False)
        embed.timestamp = datetime.datetime.now()
        await audit_log(message.guild, lcfg, embed)

@bot.event
async def on_message_edit(before, after):
    if before.author.bot or not before.guild or before.content == after.content: return
    lcfg = get_module(str(before.guild.id), "logging")
    if lcfg.get("log_messages"):
        embed = discord.Embed(title="✏️ Message Edited", color=0xFFD700)
        embed.add_field(name="Author",  value=f"{before.author} ({before.author.id})", inline=True)
        embed.add_field(name="Channel", value=before.channel.mention, inline=True)
        embed.add_field(name="Before",  value=before.content[:500] or "*(empty)*", inline=False)
        embed.add_field(name="After",   value=after.content[:500],   inline=False)
        embed.timestamp = datetime.datetime.now()
        await audit_log(before.guild, lcfg, embed)

@bot.event
async def on_member_ban(guild, user):
    lcfg = get_module(str(guild.id), "logging")
    if lcfg.get("log_bans"):
        embed = discord.Embed(title="🔨 Member Banned", description=f"{user} ({user.id})", color=0xFF0000)
        embed.timestamp = datetime.datetime.now()
        await audit_log(guild, lcfg, embed)

@bot.event
async def on_member_unban(guild, user):
    lcfg = get_module(str(guild.id), "logging")
    if lcfg.get("log_bans"):
        embed = discord.Embed(title="✅ Member Unbanned", description=f"{user} ({user.id})", color=0x39FF14)
        embed.timestamp = datetime.datetime.now()
        await audit_log(guild, lcfg, embed)

# FIX: Use ONLY on_raw_reaction_add — removed duplicate on_reaction_add handler
# on_raw_reaction_add works even for uncached messages; on_reaction_add only works
# for cached messages. Using both caused double-processing of reactions.
@bot.event
async def on_raw_reaction_add(payload):
    if payload.user_id == bot.user.id: return
    guild = bot.get_guild(payload.guild_id)
    if not guild: return
    member = guild.get_member(payload.user_id)
    if not member: return
    gid   = str(payload.guild_id)
    emoji = str(payload.emoji)

    # ── Reaction Roles ──
    rr = load_json(RR_FILE, {}).get(gid, {})
    msg_id = str(payload.message_id)
    if msg_id in rr:
        for entry in rr[msg_id].get("entries", []):
            if entry.get("emoji") == emoji:
                role = discord.utils.get(guild.roles, name=entry["role"])
                if role and role not in member.roles:
                    try: await member.add_roles(role)
                    except Exception: pass

    # ── Trivia answer ──
    if gid in active_trivia:
        game = active_trivia[gid]
        if payload.message_id == game["msg_id"] and emoji == game["correct"]:
            del active_trivia[gid]
            xp_reward = game.get("xp_reward", 10)
            data = get_xp_data()
            uid = str(payload.user_id)
            if gid not in data: data[gid] = {}
            if uid not in data[gid]: data[gid][uid] = {"xp": 0, "level": 0}
            data[gid][uid]["xp"] += xp_reward
            save_xp_data(data)
            ch = guild.get_channel(payload.channel_id)
            if ch:
                await ch.send(f"🎉 {member.mention} got it right! **{game['answer']}** +{xp_reward} XP ⛩️")

    # ── Ticket close ──
    if emoji == "🔒":
        ch = guild.get_channel(payload.channel_id)
        if ch:
            tickets = load_json(TICKETS_FILE, {})
            for t in tickets.get(gid, {}).values():
                if t.get("channel") == str(ch.id) and t.get("status") == "open":
                    await close_ticket(ch, guild, member, get_module(gid, "tickets"))
                    break

@bot.event
async def on_raw_reaction_remove(payload):
    if payload.user_id == bot.user.id: return
    gid = str(payload.guild_id)
    rr = load_json(RR_FILE, {}).get(gid, {})
    msg_id = str(payload.message_id)
    if msg_id not in rr: return
    guild = bot.get_guild(payload.guild_id)
    if not guild: return
    member = guild.get_member(payload.user_id)
    if not member: return
    emoji = str(payload.emoji)
    for entry in rr[msg_id].get("entries", []):
        if entry.get("emoji") == emoji:
            role = discord.utils.get(guild.roles, name=entry["role"])
            if role and role in member.roles:
                try: await member.remove_roles(role)
                except Exception: pass

@bot.event
async def on_message(message):
    if message.author.bot or not message.guild: return
    await bot.process_commands(message)
    if message.content.startswith(get_prefix(message.guild.id)): return

    gid = str(message.guild.id)
    if is_server_banned(gid): return
    if is_user_blacklisted(message.author.id): return

    automod_cfg = get_module(gid, "automod")
    if automod_cfg.get("enabled"):
        blocked = await run_automod(message, automod_cfg)
        if blocked: return

    xp_cfg = get_module(gid, "xp")
    if xp_cfg.get("enabled") and xp_cfg.get("xp_messages", True):
        await add_xp(message.guild, message.author, xp_cfg)

    # Active hangman answer
    if gid in active_hangman and message.channel.id == active_hangman[gid]["channel"]:
        game = active_hangman[gid]
        letter = message.content.strip().lower()
        if len(letter) == 1 and letter.isalpha():
            await handle_hangman_guess(message, game, letter)
            return

    # Active quiz answer
    if gid in active_quiz and message.channel.id == active_quiz[gid]["channel"]:
        game = active_quiz[gid]
        if message.content.strip().lower() == game["answer"].lower():
            del active_quiz[gid]
            await message.channel.send(f"🎉 {message.author.mention} got it! The character was **{game['answer']}**! ⛩️")
            return

    ch = get_chat_channel(gid)
    if message.channel.name != ch: return

    limited, lmsg = is_rate_limited(message.author.id)
    if limited:
        await message.reply(lmsg)
        return

    uid = str(message.author.id)
    if uid not in chat_histories: chat_histories[uid] = []
    q = message.content.strip()
    if not q: return

    async with message.channel.typing():
        lang, eng, _ = detect_and_translate(q)
        if lang == "English": lang = get_lang(gid)
        el = eng.lower()

        if any(kw in el for kw in ["trending", "whats popular", "hot anime"]):
            lst = await get_trending_anime(8)
            lines = ["🔥 **Trending Now** ⛩️\n"]
            for i, a in enumerate(lst, 1):
                t = a.get("title", {}).get("english") or a.get("title", {}).get("romaji", "?")
                s = f"⭐{round(a['averageScore']/10,1)}" if a.get("averageScore") else ""
                lines.append(f"**#{i}** {t[:35]} {s}")
            answer = "\n".join(lines)
        elif any(kw in el for kw in ["this season", "current season", "seasonal"]):
            season, year, lst = await get_current_season()
            s_emoji = {"WINTER":"❄️","SPRING":"🌸","SUMMER":"☀️","FALL":"🍂"}.get(season, "📅")
            lines = [f"{s_emoji} **{season.title()} {year}** ⛩️\n"]
            for a in lst[:8]:
                t = a.get("title", {}).get("english") or a.get("title", {}).get("romaji", "?")
                s = f"⭐{round(a['averageScore']/10,1)}" if a.get("averageScore") else ""
                lines.append(f"🎌 {t[:35]} {s}")
            answer = "\n".join(lines)
        elif any(kw in el for kw in ["airing today", "schedule", "airing now"]):
            day, sched = await get_todays_schedule()
            if sched:
                lines = [f"📅 **{day}'s Lineup** ⛩️\n"]
                for a in sched[:10]:
                    lines.append(f"🕐 `{a['airing_time']}` **{a['title'][:30]}** Ep{a['episode']}")
                answer = "\n".join(lines)
            else:
                answer = "😅 Schedule unavailable right now!"
        elif is_casual(eng):
            answer = casual_response(q, chat_histories[uid], lang, message.author.display_name)
        else:
            genre = detect_genre(eng)
            if genre:
                lst = await get_genre_anime(genre, 8)
                ctx = [
                    f"Title: {(a.get('title',{}).get('english') or a.get('title',{}).get('romaji','?'))}\n"
                    f"Score: {round(a['averageScore']/10,1) if a.get('averageScore') else 'N/A'}/10"
                    for a in lst
                ]
            else:
                ctx = await build_context(eng)
            answer = ask_groq(q, ctx, chat_histories[uid], lang, message.author.display_name)

        chat_histories[uid].append({"role": "user",      "content": q})
        chat_histories[uid].append({"role": "assistant",  "content": answer})
        if len(chat_histories[uid]) > 20:
            chat_histories[uid] = chat_histories[uid][-20:]

        if len(answer) <= 2000:
            await message.channel.send(answer)
        else:
            for i in range(0, len(answer), 1990):
                await message.channel.send(answer[i:i+1990])

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.MissingRequiredArgument):
        await ctx.reply("⚠️ Missing argument! Use `k!help` ⛩️")
    elif isinstance(error, commands.MissingPermissions):
        await ctx.reply("⛔ You don't have permission for that!")
    elif isinstance(error, commands.CommandNotFound):
        pass

# ── Permission check helpers ───────────────────────────────────────────────
async def mod_check(ctx):
    if not ctx.author.guild_permissions.manage_messages:
        await ctx.reply("⛔ You need **Manage Messages** permission!")
        return False
    return True

async def admin_check(ctx):
    if not ctx.author.guild_permissions.administrator:
        await ctx.reply("⛔ You need **Administrator** permission!")
        return False
    return True

# ═══════════════════════════════════════════════════════════════════════════
# MODERATION COMMANDS
# ═══════════════════════════════════════════════════════════════════════════

@bot.command(name="ban")
@commands.has_permissions(ban_members=True)
async def ban_cmd(ctx, member: discord.Member, *, reason="No reason provided"):
    await member.ban(reason=reason)
    embed = discord.Embed(title="🔨 Banned", description=f"**{member}** has been banned", color=0xFF0000)
    embed.add_field(name="Reason",    value=reason)
    embed.add_field(name="Moderator", value=ctx.author.mention)
    await ctx.send(embed=embed)

@bot.command(name="kick")
@commands.has_permissions(kick_members=True)
async def kick_cmd(ctx, member: discord.Member, *, reason="No reason provided"):
    await member.kick(reason=reason)
    embed = discord.Embed(title="👢 Kicked", description=f"**{member}** has been kicked", color=0xFF6B35)
    embed.add_field(name="Reason", value=reason)
    await ctx.send(embed=embed)

@bot.command(name="mute")
@commands.has_permissions(manage_roles=True)
async def mute_cmd(ctx, member: discord.Member, duration: int = 10, *, reason="No reason"):
    mute_role = discord.utils.get(ctx.guild.roles, name="Muted")
    if not mute_role:
        mute_role = await ctx.guild.create_role(name="Muted")
        for ch in ctx.guild.channels:
            try: await ch.set_permissions(mute_role, send_messages=False, speak=False)
            except Exception: pass
    await member.add_roles(mute_role, reason=reason)
    embed = discord.Embed(title="🔇 Muted", description=f"**{member}** muted for {duration} minutes", color=0xFFD700)
    embed.add_field(name="Reason", value=reason)
    await ctx.send(embed=embed)
    await asyncio.sleep(duration * 60)
    await member.remove_roles(mute_role)

@bot.command(name="unmute")
@commands.has_permissions(manage_roles=True)
async def unmute_cmd(ctx, member: discord.Member):
    mute_role = discord.utils.get(ctx.guild.roles, name="Muted")
    if mute_role and mute_role in member.roles:
        await member.remove_roles(mute_role)
        await ctx.reply(f"🔊 {member.mention} has been unmuted!")

@bot.command(name="warn")
@commands.has_permissions(manage_messages=True)
async def warn_cmd(ctx, member: discord.Member, *, reason="No reason"):
    warns = load_json(WARNS_FILE, {})
    gid, uid = str(ctx.guild.id), str(member.id)
    if gid not in warns: warns[gid] = {}
    if uid not in warns[gid]: warns[gid][uid] = []
    warns[gid][uid].append({"reason": reason, "mod": str(ctx.author.id), "time": datetime.datetime.now().isoformat()})
    save_json(WARNS_FILE, warns)
    count = len(warns[gid][uid])
    embed = discord.Embed(title="⚠️ Warning Issued", color=0xFFD700)
    embed.add_field(name="User",      value=member.mention, inline=True)
    embed.add_field(name="Warning #", value=str(count),     inline=True)
    embed.add_field(name="Reason",    value=reason,         inline=False)
    await ctx.send(embed=embed)

@bot.command(name="warns")
async def warns_cmd(ctx, member: discord.Member = None):
    member = member or ctx.author
    warns = load_json(WARNS_FILE, {})
    wlist = warns.get(str(ctx.guild.id), {}).get(str(member.id), [])
    if not wlist:
        await ctx.reply(f"{member.mention} has no warnings ✅")
        return
    embed = discord.Embed(title=f"⚠️ Warnings for {member}", color=0xFFD700)
    for i, w in enumerate(wlist[-10:], 1):
        ts = int(datetime.datetime.fromisoformat(w["time"]).timestamp())
        embed.add_field(name=f"#{i}", value=f"{w['reason']} — <t:{ts}:R>", inline=False)
    await ctx.send(embed=embed)

@bot.command(name="clearwarns")
@commands.has_permissions(manage_messages=True)
async def clearwarns_cmd(ctx, member: discord.Member):
    warns = load_json(WARNS_FILE, {})
    gid = str(ctx.guild.id)
    if gid in warns and str(member.id) in warns[gid]:
        warns[gid][str(member.id)] = []
        save_json(WARNS_FILE, warns)
    await ctx.reply(f"✅ Cleared all warnings for {member.mention}")

@bot.command(name="purge", aliases=["clear"])
@commands.has_permissions(manage_messages=True)
async def purge_cmd(ctx, amount: int = 10):
    if amount < 1 or amount > 100:
        await ctx.reply("⚠️ Amount must be 1–100!")
        return
    deleted = await ctx.channel.purge(limit=amount + 1)
    await ctx.send(f"🧹 Deleted {len(deleted)-1} messages!", delete_after=5)

@bot.command(name="slowmode")
@commands.has_permissions(manage_channels=True)
async def slowmode_cmd(ctx, seconds: int = 0):
    await ctx.channel.edit(slowmode_delay=seconds)
    if seconds == 0:
        await ctx.reply("⚡ Slowmode disabled!")
    else:
        await ctx.reply(f"🐌 Slowmode set to {seconds} seconds!")

@bot.command(name="lock")
@commands.has_permissions(manage_channels=True)
async def lock_cmd(ctx):
    await ctx.channel.set_permissions(ctx.guild.default_role, send_messages=False)
    await ctx.reply("🔒 Channel locked!")

@bot.command(name="unlock")
@commands.has_permissions(manage_channels=True)
async def unlock_cmd(ctx):
    await ctx.channel.set_permissions(ctx.guild.default_role, send_messages=True)
    await ctx.reply("🔓 Channel unlocked!")

# ═══════════════════════════════════════════════════════════════════════════
# XP COMMANDS
# ═══════════════════════════════════════════════════════════════════════════

@bot.command(name="rank", aliases=["level", "xp"])
async def rank_cmd(ctx, member: discord.Member = None):
    member = member or ctx.author
    data = get_xp_data()
    gid, uid = str(ctx.guild.id), str(member.id)
    info = data.get(gid, {}).get(uid, {"xp": 0, "level": 0})
    xp = info["xp"]
    level = xp_to_level(xp)
    xp_needed = int(100 * (level + 1) * 1.5)
    xp_in_level = xp
    for l in range(level):
        xp_in_level -= int(100 * (l + 1) * 1.5)
    embed = discord.Embed(title=f"⭐ {member.display_name}", color=0xFFD700)
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Level",    value=str(level), inline=True)
    embed.add_field(name="XP",       value=f"{xp_in_level} / {xp_needed}", inline=True)
    embed.add_field(name="Total XP", value=str(xp), inline=True)
    pct = int(xp_in_level / xp_needed * 20) if xp_needed > 0 else 0
    bar = "█" * pct + "░" * (20 - pct)
    embed.add_field(name="Progress", value=f"`{bar}` {int(xp_in_level/xp_needed*100) if xp_needed>0 else 0}%", inline=False)
    embed.set_footer(text="KamiAI Levels ⛩️")
    await ctx.send(embed=embed)

@bot.command(name="leaderboard", aliases=["lb"])
async def lb_cmd(ctx):
    data = get_xp_data()
    gid = str(ctx.guild.id)
    guild_data = data.get(gid, {})
    if not guild_data:
        await ctx.reply("No XP data yet! Start chatting to earn XP ⛩️")
        return
    sorted_users = sorted(guild_data.items(), key=lambda x: x[1].get("xp", 0), reverse=True)[:10]
    embed = discord.Embed(title="🏆 XP Leaderboard", color=0xFFD700)
    medals = ["🥇","🥈","🥉","4️⃣","5️⃣","6️⃣","7️⃣","8️⃣","9️⃣","🔟"]
    for i, (uid, info) in enumerate(sorted_users):
        member = ctx.guild.get_member(int(uid))
        name = member.display_name if member else f"User {uid[:6]}"
        level = xp_to_level(info.get("xp", 0))
        embed.add_field(name=f"{medals[i]} {name}", value=f"Level {level} · {info.get('xp',0)} XP", inline=False)
    embed.set_footer(text="KamiAI Levels ⛩️")
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════
# TICKET COMMANDS
# ═══════════════════════════════════════════════════════════════════════════

@bot.command(name="ticket")
async def ticket_cmd(ctx, sub: str = "new"):
    gid = str(ctx.guild.id)
    tcfg = get_module(gid, "tickets")
    if not tcfg.get("enabled"):
        await ctx.reply("🎟️ Ticket system is not enabled in this server!")
        return
    if sub in ["new", "open", "create"]:
        ch, err = await create_ticket(ctx.guild, ctx.author, tcfg)
        if err:
            await ctx.reply(f"⚠️ {err}")
        else:
            await ctx.reply(f"🎟️ Ticket created: {ch.mention}")
    elif sub in ["close", "done"]:
        closed = await close_ticket(ctx.channel, ctx.guild, ctx.author, tcfg)
        if not closed:
            await ctx.reply("⚠️ This doesn't look like an open ticket!")
    elif sub == "panel":
        if not ctx.author.guild_permissions.administrator:
            await ctx.reply("⛔ Admin only!"); return
        embed = discord.Embed(
            title="🎟️ Support Tickets",
            description="Click the button below or run `k!ticket new` to open a support ticket!\nA private channel will be created just for you.",
            color=0xFF6B35
        )
        embed.set_footer(text="KamiAI Support ⛩️")
        msg = await ctx.send(embed=embed)
        await msg.add_reaction("🎟️")
        await ctx.message.delete()

@bot.command(name="close")
async def close_cmd(ctx):
    gid = str(ctx.guild.id)
    tcfg = get_module(gid, "tickets")
    closed = await close_ticket(ctx.channel, ctx.guild, ctx.author, tcfg)
    if not closed:
        await ctx.reply("⚠️ This doesn't look like an open ticket!")

# ═══════════════════════════════════════════════════════════════════════════
# REACTION ROLES
# ═══════════════════════════════════════════════════════════════════════════

@bot.command(name="rr")
@commands.has_permissions(administrator=True)
async def rr_cmd(ctx, sub: str = "create"):
    gid = str(ctx.guild.id)
    rrcfg = get_module(gid, "reaction_roles")
    if sub == "create":
        embed = discord.Embed(
            title=rrcfg.get("rr_title", "🎭 Choose your roles!"),
            description=rrcfg.get("rr_desc", "React to assign yourself a role!"),
            color=0xFF69B4
        )
        embed.set_footer(text="KamiAI Reaction Roles ⛩️")
        msg = await ctx.send(embed=embed)
        rr_data = load_json(RR_FILE, {})
        if gid not in rr_data: rr_data[gid] = {}
        rr_data[gid][str(msg.id)] = {"entries": [], "unique": rrcfg.get("rr_unique", False)}
        save_json(RR_FILE, rr_data)
        await ctx.reply(f"✅ Reaction role panel created! Message ID: `{msg.id}`\nNow use `k!rradd {msg.id} 🎭 RoleName` to add roles.")
    elif sub == "add":
        await ctx.reply("Usage: `k!rradd <message_id> <emoji> <role_name>`")

@bot.command(name="rradd")
@commands.has_permissions(administrator=True)
async def rradd_cmd(ctx, msg_id: str, emoji: str, *, role_name: str):
    gid = str(ctx.guild.id)
    role = discord.utils.get(ctx.guild.roles, name=role_name)
    if not role:
        await ctx.reply(f"⚠️ Role '{role_name}' not found!")
        return
    rr_data = load_json(RR_FILE, {})
    if gid not in rr_data or msg_id not in rr_data[gid]:
        await ctx.reply("⚠️ Reaction role panel not found!")
        return
    rr_data[gid][msg_id]["entries"].append({"emoji": emoji, "role": role_name})
    save_json(RR_FILE, rr_data)
    try:
        ch_msg = None
        for ch in ctx.guild.text_channels:
            try:
                ch_msg = await ch.fetch_message(int(msg_id))
                if ch_msg: break
            except Exception:
                continue
        if ch_msg: await ch_msg.add_reaction(emoji)
    except Exception:
        pass
    await ctx.reply(f"✅ Added {emoji} → **{role_name}**")

# ═══════════════════════════════════════════════════════════════════════════
# TRIVIA & GAMES
# ═══════════════════════════════════════════════════════════════════════════

@bot.command(name="trivia")
async def trivia_cmd(ctx):
    gid = str(ctx.guild.id)
    if gid in active_trivia:
        await ctx.reply("⚠️ A trivia game is already running!")
        return
    q = random.choice(TRIVIA_Q)
    opts = q["opts"].copy()
    random.shuffle(opts)
    letters = ["🇦","🇧","🇨","🇩"]
    correct_letter = letters[opts.index(q["a"])]
    embed = discord.Embed(title="🎮 Anime Trivia!", description=q["q"], color=0xFFD700)
    for l, o in zip(letters, opts):
        embed.add_field(name=l, value=o, inline=True)
    tcfg = get_module(gid, "trivia")
    timeout = tcfg.get("trivia_timeout", 30)
    embed.set_footer(text=f"You have {timeout} seconds! React with the correct letter.")
    msg = await ctx.send(embed=embed)
    for l in letters: await msg.add_reaction(l)
    active_trivia[gid] = {
        "msg_id":    msg.id,
        "correct":   correct_letter,
        "answer":    q["a"],
        "channel":   ctx.channel.id,
        "xp_reward": tcfg.get("trivia_xp", 10)
    }
    await asyncio.sleep(timeout)
    if gid in active_trivia and active_trivia[gid]["msg_id"] == msg.id:
        del active_trivia[gid]
        await ctx.send(f"⏰ Time's up! The answer was: **{q['a']}**")

@bot.command(name="quiz")
async def quiz_cmd(ctx):
    """Anime character guessing quiz using AniList"""
    gid = str(ctx.guild.id)
    # FIX: use separate active_quiz dict — no collision with active_trivia
    if gid in active_quiz:
        await ctx.reply("⚠️ A quiz is already running! Type the character name or `k!reveal` to give up.")
        return
    async with ctx.typing():
        chars = [
            "Levi Ackerman","Naruto Uzumaki","Goku","Ichigo Kurosaki","Edward Elric",
            "Killua Zoldyck","Itachi Uchiha","Light Yagami","Saitama","Luffy"
        ]
        char_name = random.choice(chars)
        char = await get_character_info(char_name)
        if not char:
            await ctx.reply("😅 Couldn't fetch a character right now!")
            return
        desc = (char.get("description", "") or "")[:300].replace("\n", " ")
        embed = discord.Embed(title="👤 Who am I?", description=f"*{desc}...*", color=0x00F5FF)
        embed.set_footer(text="Type the character's name! k!reveal to give up")
        if char.get("image", {}).get("medium"):
            embed.set_thumbnail(url=char["image"]["medium"])
        await ctx.send(embed=embed)
        # FIX: stored in active_quiz, not active_trivia
        active_quiz[gid] = {"answer": char_name.lower(), "channel": ctx.channel.id}

@bot.command(name="reveal")
async def reveal_cmd(ctx):
    gid = str(ctx.guild.id)
    # FIX: check active_quiz not active_trivia
    if gid in active_quiz:
        ans = active_quiz[gid]["answer"]
        del active_quiz[gid]
        await ctx.reply(f"The answer was: **{ans.title()}**!")
    else:
        await ctx.reply("No quiz is running right now!")

@bot.command(name="hangman")
async def hangman_cmd(ctx):
    gid = str(ctx.guild.id)
    if gid in active_hangman:
        await ctx.reply("⚠️ A hangman game is already running! Use `k!hangstop` to stop it.")
        return
    word = random.choice(HANGMAN_WORDS)
    active_hangman[gid] = {"word": word, "guessed": [], "wrong": 0, "channel": ctx.channel.id}
    masked = " ".join("_" if c != " " else "/" for c in word)
    embed = discord.Embed(title="🔤 Anime Hangman!", description=f"`{masked.upper()}`\n\nGuess by typing a single letter!", color=0xFF69B4)
    embed.set_footer(text="6 wrong guesses = game over!")
    await ctx.send(embed=embed)

async def handle_hangman_guess(message, game, letter):
    word = game["word"]
    if letter in game["guessed"]:
        await message.add_reaction("🔄"); return
    game["guessed"].append(letter)
    if letter in word:
        await message.add_reaction("✅")
    else:
        game["wrong"] += 1
        await message.add_reaction("❌")
    masked = " ".join(c.upper() if c in game["guessed"] or c == " " else "_" for c in word)
    HANG = ["😊","😐","😟","😨","😰","😱","☠️"]
    face = HANG[min(game["wrong"], 6)]
    guessed_str = " ".join(g.upper() for g in game["guessed"]) or "None"
    gid = str(message.guild.id)
    if game["wrong"] >= 6:
        del active_hangman[gid]
        await message.channel.send(f"☠️ Game over! The word was **{word.upper()}**")
        return
    if all(c in game["guessed"] or c == " " for c in word):
        del active_hangman[gid]
        await message.channel.send(f"🎉 {message.author.mention} got it! The word was **{word.upper()}**!")
        return
    embed = discord.Embed(
        title=f"🔤 Hangman {face}",
        description=f"`{masked}`\nWrong: {game['wrong']}/6\nGuessed: {guessed_str}",
        color=0xFF69B4
    )
    await message.channel.send(embed=embed)

@bot.command(name="hangstop")
async def hangstop_cmd(ctx):
    gid = str(ctx.guild.id)
    if gid in active_hangman:
        word = active_hangman[gid]["word"]
        del active_hangman[gid]
        await ctx.reply(f"Game stopped! The word was **{word.upper()}**")

# ═══════════════════════════════════════════════════════════════════════════
# SERVER STATS CHANNELS
# ═══════════════════════════════════════════════════════════════════════════

@bot.command(name="setupstats")
@commands.has_permissions(administrator=True)
async def setupstats_cmd(ctx):
    gid = str(ctx.guild.id)
    scfg = get_module(gid, "serverstats")
    if not scfg.get("enabled"):
        await ctx.reply("⚠️ Enable the Server Stats module in the dashboard first!")
        return
    guild = ctx.guild
    cat_name = scfg.get("stats_category", "📊 Server Stats")
    cat = discord.utils.get(guild.categories, name=cat_name)
    if not cat:
        cat = await guild.create_category(cat_name)
    ow = {guild.default_role: discord.PermissionOverwrite(connect=False, view_channel=True)}
    created = []
    if scfg.get("stat_members"):
        await guild.create_voice_channel(f"👥 Members: {guild.member_count}", category=cat, overwrites=ow)
        created.append("Members")
    if scfg.get("stat_online"):
        online = sum(1 for m in guild.members if m.status != discord.Status.offline)
        await guild.create_voice_channel(f"🟢 Online: {online}", category=cat, overwrites=ow)
        created.append("Online")
    if scfg.get("stat_bots"):
        bots = sum(1 for m in guild.members if m.bot)
        await guild.create_voice_channel(f"🤖 Bots: {bots}", category=cat, overwrites=ow)
        created.append("Bots")
    if scfg.get("stat_boosts"):
        await guild.create_voice_channel(f"🚀 Boosts: {guild.premium_subscription_count}", category=cat, overwrites=ow)
        created.append("Boosts")
    await ctx.reply(f"✅ Created stat channels: {', '.join(created) or 'None (enable stats in dashboard)'}")

# ═══════════════════════════════════════════════════════════════════════════
# UTILITY COMMANDS
# ═══════════════════════════════════════════════════════════════════════════

@bot.command(name="serverinfo")
async def serverinfo_cmd(ctx):
    g = ctx.guild
    embed = discord.Embed(title=g.name, color=0x4169E1)
    if g.icon: embed.set_thumbnail(url=g.icon.url)
    embed.add_field(name="👥 Members",  value=g.member_count, inline=True)
    embed.add_field(name="🤖 Bots",     value=sum(1 for m in g.members if m.bot), inline=True)
    embed.add_field(name="📺 Channels", value=len(g.channels), inline=True)
    embed.add_field(name="🎭 Roles",    value=len(g.roles), inline=True)
    embed.add_field(name="🚀 Boosts",   value=g.premium_subscription_count, inline=True)
    embed.add_field(name="📅 Created",  value=g.created_at.strftime("%d %b %Y"), inline=True)
    embed.set_footer(text=f"ID: {g.id}")
    await ctx.send(embed=embed)

@bot.command(name="userinfo", aliases=["whois"])
async def userinfo_cmd(ctx, member: discord.Member = None):
    member = member or ctx.author
    embed = discord.Embed(title=str(member), color=member.color)
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="ID",      value=member.id, inline=True)
    embed.add_field(name="Joined",  value=member.joined_at.strftime("%d %b %Y") if member.joined_at else "?", inline=True)
    embed.add_field(name="Account", value=member.created_at.strftime("%d %b %Y"), inline=True)
    roles = [r.mention for r in reversed(member.roles) if r.name != "@everyone"]
    embed.add_field(name=f"Roles ({len(roles)})", value=" ".join(roles[:5]) or "None", inline=False)
    await ctx.send(embed=embed)

@bot.command(name="avatar", aliases=["av", "pfp"])
async def avatar_cmd(ctx, member: discord.Member = None):
    member = member or ctx.author
    embed = discord.Embed(title=f"{member.display_name}'s Avatar", color=0x00F5FF)
    embed.set_image(url=member.display_avatar.url)
    await ctx.send(embed=embed)

@bot.command(name="ping")
async def ping_cmd(ctx):
    latency = round(bot.latency * 1000)
    color = 0x39FF14 if latency < 100 else 0xFFD700 if latency < 200 else 0xFF2D55
    embed = discord.Embed(title="🏓 Pong!", color=color)
    embed.add_field(name="Latency", value=f"{latency}ms")
    await ctx.send(embed=embed)

@bot.command(name="embed")
@commands.has_permissions(manage_messages=True)
async def embed_cmd(ctx, title: str, *, description: str):
    embed = discord.Embed(title=title, description=description, color=0xFF6B35)
    embed.set_footer(text=f"Posted by {ctx.author.display_name}")
    await ctx.message.delete()
    await ctx.send(embed=embed)

@bot.command(name="poll")
async def poll_cmd(ctx, question: str, *options):
    if len(options) < 2:
        await ctx.reply("⚠️ Provide at least 2 options! `k!poll \"Question\" \"Option1\" \"Option2\"`")
        return
    if len(options) > 10:
        await ctx.reply("⚠️ Max 10 options!")
        return
    numbers = ["1️⃣","2️⃣","3️⃣","4️⃣","5️⃣","6️⃣","7️⃣","8️⃣","9️⃣","🔟"]
    embed = discord.Embed(title=f"📊 {question}", color=0xFFD700)
    for num, opt in zip(numbers, options):
        embed.add_field(name=f"{num} {opt}", value="\u200b", inline=False)
    embed.set_footer(text=f"Poll by {ctx.author.display_name}")
    msg = await ctx.send(embed=embed)
    for n in numbers[:len(options)]: await msg.add_reaction(n)

@bot.command(name="setprefix")
@commands.has_permissions(administrator=True)
async def setprefix_cmd(ctx, prefix: str):
    configs = load_json(CONFIGS_FILE, {})
    gid = str(ctx.guild.id)
    if gid not in configs: configs[gid] = {}
    configs[gid]["prefix"] = prefix
    save_json(CONFIGS_FILE, configs)
    _invalidate_config_cache()  # FIX: immediately refresh memory cache
    await ctx.reply(f"✅ Prefix set to `{prefix}`")

# ═══════════════════════════════════════════════════════════════════════════
# ANIME COMMANDS
# ═══════════════════════════════════════════════════════════════════════════

@bot.command(name="help")
async def help_cmd(ctx):
    p = get_prefix(ctx.guild.id) if ctx.guild else "k!"
    embed = discord.Embed(title="⛩️ KamiAI Commands", description=f"Prefix: `{p}`", color=0xFF6B35)
    embed.add_field(name="🔍 Anime",    value=f"`{p}anime` `{p}manga` `{p}character` `{p}trending` `{p}season` `{p}schedule` `{p}top` `{p}upcoming` `{p}trailer` `{p}voice` `{p}news` `{p}chapters` `{p}new`", inline=False)
    embed.add_field(name="📋 Watchlist",value=f"`{p}watchlist` `{p}watchlist add/remove/clear`", inline=False)
    embed.add_field(name="⭐ Levels",   value=f"`{p}rank` `{p}leaderboard`", inline=False)
    embed.add_field(name="🎮 Games",    value=f"`{p}trivia` `{p}quiz` `{p}reveal` `{p}hangman` `{p}hangstop` `{p}poll`", inline=False)
    embed.add_field(name="🎟️ Tickets",  value=f"`{p}ticket new/close/panel` `{p}close`", inline=False)
    embed.add_field(name="🛡️ Mod",      value=f"`{p}ban` `{p}kick` `{p}mute` `{p}unmute` `{p}warn` `{p}warns` `{p}purge` `{p}lock` `{p}unlock` `{p}slowmode`", inline=False)
    embed.add_field(name="🔧 Utils",    value=f"`{p}serverinfo` `{p}userinfo` `{p}avatar` `{p}ping` `{p}embed` `{p}setprefix` `{p}setupstats`", inline=False)
    embed.add_field(name="🎭 Roles",    value=f"`{p}rr create` `{p}rradd`", inline=False)
    embed.set_footer(text="Configure modules at your dashboard ⛩️")
    await ctx.send(embed=embed)

@bot.command(name="anime")
async def anime_cmd(ctx, *, q: str):
    async with ctx.typing():
        _, eng, _ = detect_and_translate(q)
        ctx_data = await build_context(eng, "anime")
        ans = ask_groq(q, ctx_data, chat_histories.get(str(ctx.author.id), []))
        await ctx.reply(ans[:2000])

@bot.command(name="manga")
async def manga_cmd(ctx, *, q: str):
    async with ctx.typing():
        _, eng, _ = detect_and_translate(q)
        ctx_data = await build_context(eng, "manga")
        ans = ask_groq(f"manga: {q}", ctx_data, [])
        await ctx.reply(ans[:2000])

@bot.command(name="character")
async def char_cmd(ctx, *, name: str):
    async with ctx.typing():
        char = await get_character_info(name)
        if not char:
            await ctx.reply(f"😅 Couldn't find **{name}**!")
            return
        full = char.get("name", {}).get("full", name)
        desc = (char.get("description", "") or "")[:300]
        embed = discord.Embed(title=f"👤 {full}", description=desc+"...", color=0xFFD700, url=char.get("siteUrl",""))
        if char.get("image", {}).get("medium"):
            embed.set_thumbnail(url=char["image"]["medium"])
        nodes = char.get("media", {}).get("nodes", [])
        if nodes:
            appears = ", ".join([(m.get("title",{}).get("english") or m.get("title",{}).get("romaji","?"))[:25] for m in nodes[:3]])
            embed.add_field(name="Appears In", value=appears)
        await ctx.send(embed=embed)

@bot.command(name="trending")
async def trending_cmd(ctx):
    async with ctx.typing():
        lst = await get_trending_anime(8)
        embed = discord.Embed(title="🔥 Trending Anime", color=0xFF2D55)
        for i, a in enumerate(lst, 1):
            t = a.get("title", {}).get("english") or a.get("title", {}).get("romaji", "?")
            s = f"⭐{round(a['averageScore']/10,1)}" if a.get("averageScore") else ""
            embed.add_field(name=f"{'🥇🥈🥉'[i-1] if i<=3 else f'#{i}'} {t[:35]}", value=s or "—", inline=False)
        await ctx.send(embed=embed)

@bot.command(name="season")
async def season_cmd(ctx):
    async with ctx.typing():
        season, year, lst = await get_current_season()
        s_emoji = {"WINTER":"❄️","SPRING":"🌸","SUMMER":"☀️","FALL":"🍂"}.get(season, "📅")
        embed = discord.Embed(title=f"{s_emoji} {season.title()} {year}", color=0x00F5FF)
        for a in lst[:10]:
            t = a.get("title", {}).get("english") or a.get("title", {}).get("romaji", "?")
            s = f"⭐{round(a['averageScore']/10,1)}" if a.get("averageScore") else "N/A"
            embed.add_field(name=t[:35], value=s, inline=True)
        await ctx.send(embed=embed)

@bot.command(name="schedule")
async def schedule_cmd(ctx):
    async with ctx.typing():
        day, sched = await get_todays_schedule()
        if not sched:
            await ctx.reply("😅 Schedule unavailable!"); return
        embed = discord.Embed(title=f"📅 Today ({day})", color=0x00F5FF)
        for a in sched[:10]:
            embed.add_field(name=f"🕐 {a['airing_time']} — {a['title'][:30]}", value=f"Ep {a['episode']}", inline=False)
        await ctx.send(embed=embed)

@bot.command(name="trailer")
async def trailer_cmd(ctx, *, anime: str):
    async with ctx.typing():
        t = await get_youtube_trailer(anime)
        await ctx.reply(f"🎬 **{anime.title()}** — {t['url']}")

@bot.command(name="voice")
async def voice_cmd(ctx, *, anime: str):
    async with ctx.typing():
        title, cast = await get_voice_cast(anime)
        if not cast:
            await ctx.reply(f"😅 No cast found for {anime}!"); return
        embed = discord.Embed(title=f"🎤 {title[:40]}", color=0x9B59B6)
        for c in cast[:6]:
            embed.add_field(name=f"👤 {c['character']}", value=f"🎙️ {c['voice_actor']}", inline=True)
        await ctx.send(embed=embed)

@bot.command(name="news")
async def news_cmd(ctx):
    async with ctx.typing():
        news = await get_anime_news(5)
        if not news:
            await ctx.reply("😅 No news right now!"); return
        embed = discord.Embed(title="📰 Anime News", color=0xFF6B35)
        for n in news[:4]:
            embed.add_field(name=n.get("title","")[:60], value=f"[Read]({n.get('url','')})", inline=False)
        await ctx.send(embed=embed)

@bot.command(name="chapters")
async def chapters_cmd(ctx):
    async with ctx.typing():
        chs = await get_latest_chapters(6)
        if not chs:
            await ctx.reply("😅 No chapters right now!"); return
        embed = discord.Embed(title="📖 Latest Chapters", color=0x2ECC71)
        for ch in chs[:5]:
            embed.add_field(name=f"📚 {ch['manga'][:30]}", value=f"Ch.{ch['chapter']} → [Read]({ch['url']})", inline=False)
        await ctx.send(embed=embed)

@bot.command(name="new")
async def new_cmd(ctx):
    async with ctx.typing():
        eps = await get_crunchyroll_episodes(6)
        if not eps:
            await ctx.reply("😅 Nothing new right now!"); return
        embed = discord.Embed(title="🎬 New on Crunchyroll", color=0xF47521)
        for ep in eps[:5]:
            embed.add_field(name=f"▶️ {ep['title'][:50]}", value=f"[Watch]({ep['url']})", inline=False)
        await ctx.send(embed=embed)

@bot.command(name="upcoming")
async def upcoming_cmd(ctx):
    async with ctx.typing():
        lst = await get_upcoming_anime(8)
        embed = discord.Embed(title="🔮 Upcoming Anime", color=0x9B59B6)
        for a in lst[:8]:
            t = a.get("title", {}).get("english") or a.get("title", {}).get("romaji", "?")
            sd = a.get("startDate", {})
            date_str = str(sd.get("year", "TBA")) if sd else "TBA"
            embed.add_field(name=t[:35], value=f"📅 {date_str}", inline=True)
        await ctx.send(embed=embed)

@bot.command(name="recommend")
async def recommend_cmd(ctx, *, genre: str = "action"):
    async with ctx.typing():
        g = detect_genre(genre)
        if g:
            lst = await get_genre_anime(g, 8)
            ctx_data = [
                f"Title: {(a.get('title',{}).get('english') or a.get('title',{}).get('romaji','?'))}\n"
                f"Score: {round(a['averageScore']/10,1) if a.get('averageScore') else 'N/A'}/10"
                for a in lst
            ]
            ans = ask_groq(f"recommend {genre} anime", ctx_data, [])
        else:
            ans = "Gomen! Try: action, romance, fantasy, comedy, horror, sci-fi, sports, thriller, mecha!"
        await ctx.reply(ans[:2000])

@bot.command(name="watchlist")
async def watchlist_cmd(ctx, action: str = "show", *, anime: str = None):
    # FIX: removed dead import of WATCHLIST_FILE from web_app — uses DATA_DIR directly
    wl_file = os.path.join(DATA_DIR, "watchlists.json")
    uid = str(ctx.author.id)
    wl = load_json(wl_file, {})
    if action in ["show", "list"]:
        user_wl = wl.get(uid, [])
        if not user_wl:
            await ctx.reply("📋 Your watchlist is empty! Add with `k!watchlist add Naruto`")
            return
        embed = discord.Embed(title=f"📋 {ctx.author.display_name}'s Watchlist", color=0x00F5FF)
        for i, a in enumerate(user_wl, 1):
            embed.add_field(name=f"{i}. {a['title']}", value=f"Added {a['added']}", inline=True)
        await ctx.send(embed=embed)
    elif action in ["add", "+"]:
        if not anime:
            await ctx.reply("⚠️ `k!watchlist add <anime>`"); return
        if uid not in wl: wl[uid] = []
        if len(wl[uid]) >= 50:
            await ctx.reply("⚠️ Watchlist full (50 max)!"); return
        wl[uid].append({"title": anime, "added": datetime.datetime.now().strftime("%Y-%m-%d")})
        save_json(wl_file, wl)
        await ctx.reply(f"✅ Added **{anime}**!")
    elif action in ["remove", "rm", "-"]:
        if not anime:
            await ctx.reply("⚠️ `k!watchlist remove <anime>`"); return
        before = len(wl.get(uid, []))
        wl[uid] = [a for a in wl.get(uid, []) if a["title"].lower() != anime.lower()]
        save_json(wl_file, wl)
        if len(wl.get(uid, [])) < before:
            await ctx.reply(f"🗑️ Removed **{anime}**!")
        else:
            await ctx.reply(f"⚠️ **{anime}** wasn't in your watchlist!")
    elif action == "clear":
        wl[uid] = []
        save_json(wl_file, wl)
        await ctx.reply("🧹 Cleared!")

@bot.command(name="clearchat")
async def clear_history_cmd(ctx):
    uid = str(ctx.author.id)
    chat_histories[uid] = []
    await ctx.reply("🧹 Chat history cleared! ⛩️")

@bot.command(name="stats")
async def stats_cmd(ctx):
    embed = discord.Embed(title="⛩️ KamiAI Stats", color=0xFFD700)
    embed.add_field(name="🤖 AI",        value="LLaMA 3.3 70B",     inline=True)
    embed.add_field(name="📡 Anime",     value="AniList (live)",     inline=True)
    embed.add_field(name="📖 Manga",     value="Jikan + MangaDex",   inline=True)
    embed.add_field(name="🌍 Languages", value="EN/HI/BN/JP",        inline=True)
    embed.add_field(name="🌐 Servers",   value=str(len(bot.guilds)), inline=True)
    embed.add_field(name="👥 Users",     value=str(sum(g.member_count for g in bot.guilds)), inline=True)
    await ctx.send(embed=embed)

# ═══════════════════════════════════════════════════════════════════════════
# BACKGROUND TASKS
# ═══════════════════════════════════════════════════════════════════════════

@tasks.loop(minutes=5)
async def broadcast_checker():
    if not os.path.exists(BROADCAST_FILE): return
    b = load_json(BROADCAST_FILE, {})
    if not b or b.get("sent", True): return
    msg = b.get("message", "")
    if not msg: return
    count = 0
    for guild in bot.guilds:
        gid = str(guild.id)
        if is_server_banned(gid): continue
        ch_name = get_chat_channel(gid)
        ch = discord.utils.get(guild.text_channels, name=ch_name) or guild.system_channel
        if not ch:
            for c in guild.text_channels:
                if c.permissions_for(guild.me).send_messages:
                    ch = c; break
        if ch:
            try:
                embed = discord.Embed(title="📢 KamiAI Announcement", description=msg, color=0xFF6B35)
                await ch.send(embed=embed)
                count += 1
            except Exception:
                pass
    b["sent"] = True
    save_json(BROADCAST_FILE, b)
    print(f"📢 Broadcast sent to {count} servers")

@tasks.loop(minutes=10)
async def stats_updater():
    for guild in bot.guilds:
        gid = str(guild.id)
        scfg = get_module(gid, "serverstats")
        if not scfg.get("enabled"): continue
        cat_name = scfg.get("stats_category", "📊 Server Stats")
        cat = discord.utils.get(guild.categories, name=cat_name)
        if not cat: continue
        for ch in cat.voice_channels:
            try:
                if "Members:" in ch.name:
                    await ch.edit(name=f"👥 Members: {guild.member_count}")
                elif "Online:" in ch.name:
                    online = sum(1 for m in guild.members if m.status != discord.Status.offline)
                    await ch.edit(name=f"🟢 Online: {online}")
                elif "Boosts:" in ch.name:
                    await ch.edit(name=f"🚀 Boosts: {guild.premium_subscription_count}")
            except Exception:
                pass

ANIME_TIPS = [
    "⛩️ Did you know? The longest running anime is *Sazae-san* with 7,000+ episodes!",
    "⛩️ Attack on Titan was rejected by many publishers before it got serialized!",
    "⛩️ One Piece creator Eiichiro Oda has been drawing the manga since 1997!",
    "⛩️ Fullmetal Alchemist: Brotherhood has a 97% approval rating on AniList!",
    "⛩️ Hayao Miyazaki came out of retirement to make *The Boy and the Heron* (2023)!",
    "⛩️ Jujutsu Kaisen's art style was heavily influenced by Bleach creator Tite Kubo!",
    "⛩️ Dragon Ball Z was so popular in France it aired before Japan in some regions!",
    "⛩️ Hunter x Hunter has been on hiatus more than it has been publishing!",
]

@tasks.loop(hours=24)
async def daily_tips():
    tip = random.choice(ANIME_TIPS)
    for guild in bot.guilds:
        gid = str(guild.id)
        acfg = get_module(gid, "announcements")
        if not acfg.get("enabled") or not acfg.get("daily_tip"): continue
        ch_name = acfg.get("tips_channel", "")
        ch = discord.utils.get(guild.text_channels, name=ch_name.lstrip("#")) if ch_name else None
        if ch:
            try: await ch.send(tip)
            except Exception: pass

@tasks.loop(minutes=30)
async def yt_checker():
    """Placeholder for YouTube feed checker."""
    pass

# ── Run ────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("⚠️  DISCORD_TOKEN not set!")
    else:
        bot.run(DISCORD_TOKEN)
