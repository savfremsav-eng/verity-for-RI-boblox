import os
import json
import time
import requests
import discord
from datetime import datetime, timezone

# ---------- Config ----------
DISCORD_TOKEN       = os.environ.get('DISCORD_BOT_TOKEN')
ROBLOX_API_KEY      = os.environ.get('ROBLOX_API_KEY')
UNIVERSE_ID         = os.environ.get('ROBLOX_UNIVERSE_ID')
DATASTORE_NAME      = os.environ.get('ROBLOX_DATASTORE_NAME', 'RivalryIsland_DataHistory')
DATASTORE_SCOPE     = os.environ.get('ROBLOX_DATASTORE_SCOPE', 'global')
ENTRY_KEY_TEMPLATE  = os.environ.get('ROBLOX_ENTRY_KEY_TEMPLATE', 'u_{user_id}')
BOT_PREFIX          = os.environ.get('BOT_PREFIX', 'sudo ')

# ---------- Helpers: parsing ----------
def parse_json_field(value):
    """String-value fields that hold JSON ([] / {}) -> real list/dict."""
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value:
        return value
    try:
        return json.loads(value)
    except Exception:
        return value


def parse_skin(entry):
    """'Character/Skin' -> ('Character', 'Skin'). 'Skin' -> ('', 'Skin')."""
    s = str(entry).strip()
    if "/" in s:
        char, _, skin = s.partition("/")
        return char.strip(), skin.strip()
    return "", s


def format_skin_list(raw):
    """Returns list of (character, skin) pairs. Handles dict / list / str formats."""
    data = parse_json_field(raw)
    pairs = []
    if isinstance(data, dict):
        for k, v in data.items():
            # value may be "Character/Skin" or just "Skin" with character in key
            source = str(v) if "/" in str(v) else str(k)
            char, skin = parse_skin(source)
            if not char and "/" not in str(v):
                char = str(k)
            if not skin:
                skin = str(v) if v else "Default"
            pairs.append((char, skin))
    elif isinstance(data, list):
        for item in data:
            pairs.append(parse_skin(item))
    return pairs


def format_star_list(raw):
    data = parse_json_field(raw)
    if isinstance(data, list):
        return [str(x) for x in data]
    if isinstance(data, dict):
        return [str(k) for k in data.keys()]
    if isinstance(data, str) and data:
        return [data]
    return []


def fmt_number(n):
    try:
        return f"{int(n):,}"
    except Exception:
        return str(n)


def fmt_timer(ts):
    try:
        ts = int(ts)
    except Exception:
        return "—"
    if ts == 0:
        return "—"
    now = int(time.time())
    if ts <= now:
        return "expired"
    secs = ts - now
    if secs < 3600:
        return f"in {secs // 60}m"
    if secs < 86400:
        return f"in {secs // 3600}h {(secs % 3600) // 60}m"
    return f"in {secs // 86400}d {(secs % 86400) // 3600}h"


def fmt_date(ts):
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%d.%m.%Y")
    except Exception:
        return "—"


def chunk_lines(lines, max_len=1000):
    """Split lines into chunks so each fits Discord's 1024-char field limit."""
    chunks, current = [], ""
    for line in lines:
        if len(current) + len(line) + 1 > max_len:
            if current:
                chunks.append(current.rstrip())
            current = ""
        current += line + "\n"
    if current:
        chunks.append(current.rstrip())
    return chunks or [""]


def make_long_fields(name, lines):
    """Return list of (field_name, value, inline=False) — splitting if needed."""
    if not lines:
        return []
    chunks = chunk_lines(lines)
    total = len(chunks)
    out = []
    for i, chunk in enumerate(chunks, 1):
        suffix = f" ({i}/{total})" if total > 1 else ""
        out.append((name + suffix, chunk, False))
    return out


# ---------- Roblox API ----------
def get_user_id(username):
    try:
        r = requests.post(
            "https://users.roblox.com/v1/usernames/users",
            json={"usernames": [username]},
            timeout=10,
        )
        if r.status_code != 200:
            return None
        d = r.json()
        return d['data'][0]['id'] if d.get('data') else None
    except Exception:
        return None


def get_user_info(user_id):
    try:
        r = requests.get(f"https://users.roblox.com/v1/users/{user_id}", timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def get_avatar_url(user_id):
    try:
        r = requests.get(
            f"https://thumbnails.roblox.com/v1/users/avatar-headshot"
            f"?userIds={user_id}&size=150x150&format=Png&isCircular=false",
            timeout=5,
        )
        if r.status_code == 200:
            d = r.json()
            if d.get('data'):
                return d['data'][0].get('imageUrl')
    except Exception:
        pass
    return None


def get_history(user_id):
    if not ROBLOX_API_KEY or not UNIVERSE_ID:
        return None, "missing_config"
    key = ENTRY_KEY_TEMPLATE.format(user_id=user_id)
    url = (
        f"https://apis.roblox.com/cloud/v2/universes/{UNIVERSE_ID}"
        f"/data-stores/{DATASTORE_NAME}/scopes/{DATASTORE_SCOPE}/entries/{key}"
    )
    try:
        r = requests.get(url, headers={"x-api-key": ROBLOX_API_KEY}, timeout=10)
        if r.status_code == 200:
            return r.json(), None
        if r.status_code == 404:
            return None, "no_data"
        return None, f"HTTP {r.status_code}: {r.text[:300]}"
    except Exception as e:
        return None, str(e)


def parse_history(raw):
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            return None
    return raw


# ---------- Discord client ----------
intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)


@client.event
async def on_ready():
    print(f"✅ Logged in as {client.user}")


@client.event
async def on_message(message):
    if message.author.bot:
        return
        
    print(f"DEBUG: new msg: '{message.content}'")
    
    if not message.content.startswith(BOT_PREFIX):
        return

    tail = message.content[len(BOT_PREFIX):].strip()
    if not tail:
        return
    username = tail.split()[0]

    await message.channel.typing()

    user_id = get_user_id(username)
    if not user_id:
        await message.reply(f"❌ Roblox user `{username}` not found.")
        return

    info = get_user_info(user_id) or {}
    avatar = get_avatar_url(user_id)

    # -------- Base embed --------
    embed = discord.Embed(
        title=f"🏝️ {info.get('displayName', username)} (@{info.get('name', username)})",
        url=f"https://www.roblox.com/users/{user_id}/profile",
        color=discord.Color.gold(),
    )
    if avatar:
        embed.set_thumbnail(url=avatar)
    embed.set_footer(text=f"User ID: {user_id}")

    # -------- Fetch data --------
    data, error = get_history(user_id)
    if error == "missing_config":
        embed.add_field(name="⚠️ Config", value="`ROBLOX_API_KEY` or `ROBLOX_UNIVERSE_ID` missing.", inline=False)
        await message.reply(embed=embed); return
    if error == "no_data":
        embed.add_field(name="📭 No Data", value="No saved data found for this player.", inline=False)
        await message.reply(embed=embed); return
    if error:
        embed.add_field(name="⚠️ API Error", value=error[:1000], inline=False)
        await message.reply(embed=embed); return

    history = parse_history(data.get('value'))
    if not isinstance(history, dict) or not history:
        embed.add_field(name="📭 No Data", value="Empty history store.", inline=False)
        await message.reply(embed=embed); return

    date_keys = sorted(
        [k for k in history.keys() if isinstance(k, str) and len(k) >= 10 and k[:4].isdigit()],
        reverse=True,
    )
    if not date_keys:
        embed.add_field(name="📭 No Data", value="No dated snapshots found.", inline=False)
        await message.reply(embed=embed); return

    latest_date = date_keys[0]
    latest = history[latest_date] or {}
    days_available = len(date_keys)

    embed.description = (
        f"📅 Latest save: **{latest_date}** · "
        f"History: **{days_available}** day{'s' if days_available != 1 else ''}"
    )

    # -------- Build field list --------
    fields = []

    # Core
    fields.append(("💰 Cash", f"`{fmt_number(latest.get('Cash', 0))}`", True))
    fields.append(("⭐ XP", f"`{fmt_number(latest.get('XP', 0))}`", True))
    fields.append(("🏆 Total Wins", f"`{fmt_number(latest.get('TotalWins', 0))}`", True))

    fields.append(("🎮 Games Played", f"`{fmt_number(latest.get('GamesPlayed', 0))}`", True))
    fields.append(("🎯 Rounds Played", f"`{fmt_number(latest.get('RoundsPlayed', 0))}`", True))
    if latest.get('ChallengeWins'):
        fields.append(("🥇 Challenge Wins", f"`{fmt_number(latest['ChallengeWins'])}`", True))

    if latest.get('TotalCashEarned'):
        fields.append(("💵 Total Cash Earned", f"`{fmt_number(latest['TotalCashEarned'])}`", True))
    if latest.get('StatuesFound'):
        fields.append(("🗿 Statues Found", f"`{fmt_number(latest['StatuesFound'])}`", True))
    if latest.get('TimesVotedOut'):
        fields.append(("🗳️ Times Voted Out", f"`{fmt_number(latest['TimesVotedOut'])}`", True))
    if latest.get('BoatSikes'):
        fields.append(("🚤 BoatSikes", f"`{fmt_number(latest['BoatSikes'])}`", True))

    # Selected character/skin
    fields.append(("👤 Selected Character", f"**{latest.get('SelectedCharacter') or '—'}**", True))
    fields.append(("🎨 Selected Skin", f"**{latest.get('SelectedSkin') or 'Default'}**", True))

    # Equipped skins
    equipped_skins = format_skin_list(latest.get('EquippedSkins', '{}'))
    if equipped_skins:
        lines = [f"• `{c}` → **{s}**" if c else f"• **{s}**" for c, s in equipped_skins]
        fields.extend(make_long_fields("🎨 Equipped Skins", lines))

    # Owned skins (FULL)
    owned_skins = format_skin_list(latest.get('OwnedSkins', '[]'))
    if owned_skins:
        lines = [f"• `{c}` → **{s}**" if c else f"• **{s}**" for c, s in owned_skins]
        fields.extend(make_long_fields("🎒 Owned Skins", lines))

    # Owned characters (FULL)
    owned_chars = parse_json_field(latest.get('OwnedCharacters', '[]'))
    if isinstance(owned_chars, list) and owned_chars:
        lines = [f"• **{c}**" for c in owned_chars]
        fields.extend(make_long_fields("👥 Owned Characters", lines))

    # Owned perks (FULL)
    owned_perks = parse_json_field(latest.get('OwnedPerks', '[]'))
    if isinstance(owned_perks, list) and owned_perks:
        lines = [f"• {p}" for p in owned_perks]
        fields.extend(make_long_fields("⚡ Owned Perks", lines))

    # Owned packs (FULL)
    owned_packs = parse_json_field(latest.get('OwnedPacks', '[]'))
    if isinstance(owned_packs, list) and owned_packs:
        lines = [f"• {p}" for p in owned_packs]
        fields.extend(make_long_fields("🎁 Owned Packs", lines))

    # Safety Stars (FULL)
    stars = format_star_list(latest.get('OwnedSafetyStars', '[]'))
    if stars:
        lines = [f"• ⭐ **{s}**" for s in stars]
        fields.extend(make_long_fields("⭐ Owned Safety Stars", lines))

    if latest.get('EquippedSafetyStar'):
        fields.append(("✨ Equipped Star", f"⭐ **{latest['EquippedSafetyStar']}**", False))

    # Timers (no Starter Pack)
    daily = latest.get('DailyFreebieAt', 0)
    if daily:
        fields.append(("🎁 Daily Freebie", f"`{fmt_timer(daily)}`", True))

    saved_at = latest.get('_savedAt', 0)
    if saved_at:
        fields.append(("💾 Snapshot Time", f"`{fmt_date(saved_at)}`", True))

    # -------- Distribute across embeds (Discord limits) --------
    embeds = [embed]
    current = embed
    char_count = len(embed.title or "") + len(embed.description or "")

    for name, value, inline in fields:
        if len(current.fields) >= 24 or (char_count + len(name) + len(value) + 20) > 5500:
            current = discord.Embed(color=discord.Color.gold())
            current.set_author(name=f"{info.get('displayName', username)} — continued")
            embeds.append(current)
            char_count = 0
        current.add_field(name=name, value=value, inline=inline)
        char_count += len(name) + len(value)

    try:
        await message.reply(embeds=embeds)
    except discord.HTTPException as e:
        await message.reply(f"❌ Failed to send embed: {e}")


if __name__ == '__main__':
    if not DISCORD_TOKEN:
        raise SystemExit("DISCORD_BOT_TOKEN not set")
    client.run(DISCORD_TOKEN)
