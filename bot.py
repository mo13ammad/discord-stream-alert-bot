# (c) 2025 ViraUp (viraup.com) - All rights reserved.
import os, re, json, asyncio, time, aiohttp
from typing import Dict, List, Tuple, Optional, Set
from dotenv import load_dotenv
import discord
from discord.ext import commands

load_dotenv()

TOKEN  = os.getenv("DISCORD_TOKEN", "")
GUILD_ID = int(os.getenv("GUILD_ID", "0"))
ROLE_ID  = int(os.getenv("STREAM_ROLE_ID", "0"))
ANNOUNCE_CH_ID = int(os.getenv("ANNOUNCE_CHANNEL_ID", "0"))
ADMIN_CHANNEL_ID = int(os.getenv("ADMIN_CHANNEL_ID", "0"))

# اعلان فقط هنگام شروع (بدون پیام پایان)
KEYWORDS = [s.strip().lower() for s in os.getenv("STREAM_TITLE_KEYWORDS", "NoxRP").split(",")]
ANNOUNCE_TEMPLATE = os.getenv("ANNOUNCE_TEMPLATE", "@here 🎥 {user} لایو شد در {platform}: {url} — {title}")
TWITCH_POLL_SECS = int(os.getenv("TWITCH_POLL_SECS", "30"))
KICK_POLL_SECS   = int(os.getenv("KICK_POLL_SECS", "30"))
DATA_FILE = os.getenv("STREAMERS_DB", "streamers.json")
REQUIRE_KEYWORDS = os.getenv("REQUIRE_KEYWORDS", "1") not in ("0","false","no")

# Twitch (Helix)
TWITCH_CLIENT_ID = os.getenv("TWITCH_CLIENT_ID", "")
TWITCH_CLIENT_SECRET = os.getenv("TWITCH_CLIENT_SECRET", "")

# Kick OAuth (App Access Token) — official
KICK_CLIENT_ID = os.getenv("KICK_CLIENT_ID", "")
KICK_CLIENT_SECRET = os.getenv("KICK_CLIENT_SECRET", "")

intents = discord.Intents.default()
intents.members = True
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# --------------- Persistence ---------------
def load_db() -> List[Dict]:
    if not os.path.exists(DATA_FILE): return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f: return json.load(f)
    except Exception: return []

def save_db(items: List[Dict]) -> None:
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)

def parse_link(link: str) -> Optional[Tuple[str, str, str]]:
    s = link.strip()
    m = re.search(r"^(https?://)?(www\.)?(twitch\.tv|kick\.com)/([A-Za-z0-9_.\-|]+)", s, re.I)
    if not m: return None
    domain = m.group(3).lower()
    slug = m.group(4).split("/")[0].split("?")[0]
    platform = "twitch" if "twitch.tv" in domain else "kick"
    url = f"https://{domain}/{slug}"
    return platform, slug.lower(), url

def title_matches(title: str) -> bool:
    if not REQUIRE_KEYWORDS: return True
    t = (title or "").lower()
    return any(k in t for k in KEYWORDS)

def get_guild() -> Optional[discord.Guild]:
    return bot.get_guild(GUILD_ID)

def get_role(g: discord.Guild) -> Optional[discord.Role]:
    return g.get_role(ROLE_ID)

def get_channel() -> Optional[discord.TextChannel]:
    g = get_guild()
    return g.get_channel(ANNOUNCE_CH_ID) if g else None

async def ensure_role(member: discord.Member, should_have: bool):
    r = get_role(member.guild)
    if not r: return
    has = r in member.roles
    if should_have and not has:
        await member.add_roles(r, reason="Auto stream role")
    elif not should_have and has:
        await member.remove_roles(r, reason="Silent off")

# --------------- Commands ---------------
@commands.check
async def admin_channel_only(ctx: commands.Context):
    return ctx.guild and ctx.guild.id == GUILD_ID and (ADMIN_CHANNEL_ID == 0 or ctx.channel.id == ADMIN_CHANNEL_ID)

@bot.command(name="addstreamer")
@admin_channel_only
async def addstreamer(ctx: commands.Context, link: str, member_mention: Optional[str] = None):
    if not ctx.message.mentions:
        return await ctx.reply("باید منشن کنید: `!addstreamer <link> @member`")
    parsed = parse_link(link)
    if not parsed: return await ctx.reply("لینک معتبر نیست.")
    platform, slug, url = parsed
    member = ctx.message.mentions[0]

    items = load_db()
    entry = next((e for e in items if str(e["member_id"]) == str(member.id)), None)
    if not entry:
        entry = {"member_id": str(member.id), "links": []}
        items.append(entry)
    if any(l["platform"] == platform and l["slug"] == slug for l in entry["links"]):
        return await ctx.reply("این لینک قبلاً برای این کاربر ثبت شده.")
    entry["links"].append({"platform": platform, "slug": slug, "url": url})
    save_db(items)
    await ctx.reply(f"ثبت شد: {platform}/{slug} → {member.mention}")

@bot.command(name="delstreamer")
@admin_channel_only
async def delstreamer(ctx: commands.Context, link: str, member_mention: Optional[str] = None):
    if not ctx.message.mentions:
        return await ctx.reply("باید منشن کنید: `!delstreamer <link> @member`")
    parsed = parse_link(link)
    if not parsed: return await ctx.reply("لینک معتبر نیست.")
    platform, slug, _ = parsed
    member = ctx.message.mentions[0]

    items = load_db()
    changed = False
    for e in items:
        if str(e["member_id"]) == str(member.id):
            before = len(e["links"])
            e["links"] = [l for l in e["links"] if not (l["platform"]==platform and l["slug"]==slug)]
            changed = changed or (len(e["links"]) != before)
    if changed:
        save_db(items); return await ctx.reply("حذف شد.")
    await ctx.reply("پیدا نشد.")

@bot.command(name="liststreamers")
@admin_channel_only
async def liststreamers(ctx: commands.Context):
    items = load_db()
    if not items: return await ctx.reply("لیستی ثبت نشده.")
    out = []
    for e in items:
        m = ctx.guild.get_member(int(e["member_id"]))
        tag = m.mention if m else e["member_id"]
        links = ", ".join([f"{l['platform']}:{l['slug']}" for l in e["links"]]) or "-"
        out.append(f"- {tag} → {links}")
    await ctx.reply("\n".join(out))

# --------------- Twitch (Helix) ---------------
_twitch_token = ""
_twitch_token_exp = 0.0
async def _get_twitch_token(session: aiohttp.ClientSession) -> str:
    global _twitch_token, _twitch_token_exp
    now = time.time()
    if _twitch_token and now < _twitch_token_exp - 60: return _twitch_token
    if not TWITCH_CLIENT_ID or not TWITCH_CLIENT_SECRET: return ""
    data = {"client_id": TWITCH_CLIENT_ID, "client_secret": TWITCH_CLIENT_SECRET, "grant_type": "client_credentials"}
    async with session.post("https://id.twitch.tv/oauth2/token", data=data, timeout=15) as r:
        if r.status != 200: return ""
        js = await r.json()
    _twitch_token = js.get("access_token", "")
    _twitch_token_exp = now + js.get("expires_in", 3600)
    return _twitch_token

async def twitch_is_live_and_title(session: aiohttp.ClientSession, slug: str) -> Tuple[bool, str, str]:
    token = await _get_twitch_token(session)
    if not token: return False, "", f"https://www.twitch.tv/{slug}"
    headers = {"Client-Id": TWITCH_CLIENT_ID, "Authorization": f"Bearer {token}"}
    url = f"https://api.twitch.tv/helix/streams?user_login={slug}"
    async with session.get(url, headers=headers, timeout=10) as r:
        if r.status != 200: return False, "", f"https://www.twitch.tv/{slug}"
        js = await r.json()
    data = (js.get("data") or [])
    if not data: return False, "", f"https://www.twitch.tv/{slug}"
    d = data[0]
    return True, d.get("title",""), f"https://www.twitch.tv/{slug}"

# --------------- Kick (Official Public API) ---------------
_kick_token = ""
_kick_token_exp = 0.0
async def _get_kick_app_token(session: aiohttp.ClientSession) -> str:
    """OAuth 2.1 Client Credentials → App Access Token (host: id.kick.com)."""
    # Docs: https://docs.kick.com/getting-started/generating-tokens-oauth2-flow (App Access Token) 
    global _kick_token, _kick_token_exp
    now = time.time()
    if _kick_token and now < _kick_token_exp - 60: return _kick_token
    if not KICK_CLIENT_ID or not KICK_CLIENT_SECRET: return ""
    data = {"grant_type": "client_credentials", "client_id": KICK_CLIENT_ID, "client_secret": KICK_CLIENT_SECRET}
    async with session.post("https://id.kick.com/oauth/token", data=data, timeout=15) as r:
        if r.status != 200: return ""
        js = await r.json()
    _kick_token = js.get("access_token","")
    _kick_token_exp = now + js.get("expires_in", 3600)
    return _kick_token

async def kick_is_live_and_title(session: aiohttp.ClientSession, slug: str) -> Tuple[bool, str, str]:
    """
    GET https://api.kick.com/public/v1/channels?slug=<slug>  → stream.is_live, stream_title
    Docs: Channels (public/v1) + Livestreams. 
    """
    token = await _get_kick_app_token(session)
    if not token:  # بدون توکن دسترسی ندارد
        return False, "", f"https://kick.com/{slug}"
    headers = {"Authorization": f"Bearer {token}"}
    # می‌توان چند slug داد؛ ما تک‌اسلاگ را ساده می‌زنیم
    url = f"https://api.kick.com/public/v1/channels?slug={slug}"
    async with session.get(url, headers=headers, timeout=10) as r:
        if r.status != 200:
            return False, "", f"https://kick.com/{slug}"
        js = await r.json()
    arr = js.get("data") or []
    if not arr:
        return False, "", f"https://kick.com/{slug}"
    ch = arr[0]
    stream = ch.get("stream") or {}
    is_live = bool(stream.get("is_live"))
    title = ch.get("stream_title") or ""
    return (is_live, title, f"https://kick.com/{slug}")

# --------------- Polling Core ---------------
announced_live: Set[int] = set()
live_cache: Dict[int, bool] = {}

async def check_loop():
    await bot.wait_until_ready()
    g = get_guild()
    if not g: return
    async with aiohttp.ClientSession() as session:
        while not bot.is_closed():
            items = load_db()
            for e in items:
                mid = int(e["member_id"])
                m = g.get_member(mid)
                if not m:
                    live_cache.pop(mid, None)
                    announced_live.discard(mid)
                    continue

                any_live = False
                best_title, best_url, best_platform = "", "", ""
                for l in e.get("links", []):
                    if l["platform"] == "twitch":
                        is_live, title, url = await twitch_is_live_and_title(session, l["slug"])
                    else:
                        is_live, title, url = await kick_is_live_and_title(session, l["slug"])
                    if is_live and title_matches(title):
                        any_live = True
                        best_title, best_url, best_platform = title, url, l["platform"]
                        break

                was_live = live_cache.get(m.id, False)
                if any_live and not was_live:
                    live_cache[m.id] = True
                    await ensure_role(m, True)
                    if m.id not in announced_live:
                        ch = get_channel()
                        if ch:
                            msg = ANNOUNCE_TEMPLATE.format(user=m.mention, platform=best_platform, url=best_url, title=best_title)
                            await ch.send(msg)
                        announced_live.add(m.id)
                elif (not any_live) and was_live:
                    live_cache[m.id] = False
                    # بدون پیام پایان؛ فقط نقش را بی‌صدا بردار
                    await ensure_role(m, False)
                    announced_live.discard(m.id)

            await asyncio.sleep(min(TWITCH_POLL_SECS, KICK_POLL_SECS))

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} | Guild {GUILD_ID}")
    bot.loop.create_task(check_loop())

bot.run(TOKEN)
