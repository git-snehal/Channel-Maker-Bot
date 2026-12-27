"""
Anime Channel Creator Userbot
==============================

Commands (work in your own Saved Messages / any admin PM with yourself):

  /makechannel       Start a new batch. Bot asks Private/Public, Admins, Link bot, Folder, then your
                     anime list, and shows what it understood before you send `start`.
  /addadmin          Start a batch to add specified admins/bots to a list of channels.
  /setsticker        Reply to a sticker to save it as the default sticker to post after anime info cards.
  /resume            Resume an interrupted batch, or retry the items that had problems.
  /setfolder <name>  Change the Telegram folder new channels of this batch go into.
  /status            Show current progress of an in-progress batch, if any.
  /report            Retrieve the report for the current or last saved batch.
  /cancel            Stop the current batch (after the channel it is working on).
                     /resume can continue it later.
"""

import asyncio
import difflib
import io
import json
import logging
import os
import random
import re
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime

from dotenv import load_dotenv
from PIL import Image, ImageOps
from telethon import TelegramClient, events
from telethon.errors import FloodWaitError
from telethon.tl.functions.channels import (
    CreateChannelRequest,
    EditAdminRequest,
    EditPhotoRequest,
    InviteToChannelRequest,
)
from telethon.tl.functions.messages import (
    ExportChatInviteRequest,
    GetDialogFiltersRequest,
    UpdateDialogFilterRequest,
)
from telethon.tl.types import (
    ChatAdminRights,
    DialogFilter,
    DialogFilterChatlist,
    DocumentAttributeSticker,
    InputChatUploadedPhoto,
    InputPeerChannel,
    MessageService,
)

# ---------------------------------------------------------------------------
# Logging Setup
# ---------------------------------------------------------------------------
logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger("AnimeChannelBot")

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------
load_dotenv()

def _int_env(name, default=None):
    val = os.getenv(name)
    if val is None or val.strip() == "":
        return default
    return int(val)

API_ID = _int_env("API_ID")
API_HASH = os.getenv("API_HASH")
SESSION_NAME = os.getenv("SESSION_NAME", "anime_channel_bot")
OWNER_ID = _int_env("OWNER_ID")
TARGET_GROUP = os.getenv("TARGET_GROUP")
TMDB_API_KEY = (os.getenv("TMDB_API_KEY") or "").strip()

STATE_FILE = os.path.join(os.path.dirname(__file__), "state.json")
STICKER_PATH = os.path.join(os.path.dirname(__file__), "default_sticker.webp")

# Slower delays to completely prevent flood waits
MIN_DELAY = _int_env("MIN_DELAY", 45)
MAX_DELAY = _int_env("MAX_DELAY", 75)

COOLDOWN_EVERY = _int_env("COOLDOWN_EVERY", 5)
COOLDOWN_MIN = _int_env("COOLDOWN_MIN", 300)
COOLDOWN_MAX = _int_env("COOLDOWN_MAX", 600)

if API_ID is None or not API_HASH:
    raise SystemExit("Missing API_ID / API_HASH in .env file.")

DAY_NAMES = {
    "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday",
}

client = TelegramClient(SESSION_NAME, API_ID, API_HASH)

# ---------------------------------------------------------------------------
# State persistence
# ---------------------------------------------------------------------------

def load_state():
    if not os.path.exists(STATE_FILE):
        return None
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    tmp_path = STATE_FILE + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, STATE_FILE)


def load_saved_sticker():
    if os.path.exists(STICKER_PATH):
        return STICKER_PATH
    return None


# ---------------------------------------------------------------------------
# Helper: Send long messages safely by chunking
# ---------------------------------------------------------------------------

async def send_long_message(event, text, **kwargs):
    max_length = 4000
    if len(text) <= max_length:
        await event.respond(text, **kwargs)
        return
    
    lines = text.splitlines()
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) + 1 > max_length:
            await event.respond(chunk.strip(), **kwargs)
            chunk = line + "\n"
        else:
            chunk += line + "\n"
    if chunk.strip():
        await event.respond(chunk.strip(), **kwargs)


# ---------------------------------------------------------------------------
# Robust List Parser & Command Formatting
# ---------------------------------------------------------------------------

BULLET_RE = re.compile(r"^(?:[•➢▪◦‣●]|[-*]\s)")
AIR_DATE_RE = re.compile(r"\s+[-–—]\s+\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\s*$")


def plain_letters(text):
    """Turn styled letters such as '𝗠𝗢𝗡𝗗𝗔𝗬' into normal ones."""
    return "".join(
        unicodedata.normalize("NFKC", ch) if 0x1D400 <= ord(ch) <= 0x1D7FF else ch
        for ch in text
    )


def parse_schedule(text, current_day=None):
    """Read the boxed schedule: '╔ DAY' headers, and titles written as
    '❯ title ❞' that may wrap over several '│' lines."""
    items = []
    title = None  # words of the title being read

    def close_title():
        nonlocal title
        name = " ".join(" ".join(title or []).split())
        if name:
            items.append({"day": current_day, "name": name})
        title = None

    for raw_line in text.splitlines():
        line = raw_line.strip().lstrip("│┃|").strip()
        if "╔" in line:
            close_title()
            letters = re.sub(r"[\W_]+", "", line.split("╔", 1)[1]).lower()
            if letters in DAY_NAMES:
                current_day = letters.capitalize()
            continue
        if line.startswith("❯"):
            close_title()
            title = []
            line = line[1:]
        elif line.startswith(("⏰", "╰", "╭")):
            close_title()
        if title is None:
            continue
        words, end_mark, _ = line.partition("❞")
        title.append(words)
        if end_mark:
            close_title()

    # Still open: the message was cut in the middle of a title.
    open_title = " ".join(" ".join(title or []).split())
    return items, [], current_day, open_title


def parse_list(text, current_day=None):
    """Return (items, ignored_lines, last_day, open_title).

    The boxed schedule format is handled by parse_schedule. For other lists:
    If the list uses bullets, lines without one are headings and are ignored.
    Otherwise every line that isn't a day name is a title. A trailing air date
    such as " - 04/01/2027" is removed from the name.
    """
    text = plain_letters(text)
    if any(mark in text for mark in "❯❞╔╭╰┊"):
        return parse_schedule(text, current_day)

    items = []
    ignored = []
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    has_bullets = any(BULLET_RE.match(line) for line in lines)

    for line in lines:
        if set(line).issubset({"─", "-", "_", "═", "━"}):
            continue

        # Compare letters only, so "❄️ Monday" and "🔗 Monday:" both match.
        letters = re.sub(r"[\W_]+", "", line).lower()
        if not letters:  # decoration only
            continue
        if letters in DAY_NAMES:
            current_day = letters.capitalize()
            continue

        if has_bullets and not BULLET_RE.match(line):
            ignored.append(line)
            continue

        cleaned = re.sub(r"^[•\-\*➢▪◦‣●\s🔗]+", "", line).strip()
        cleaned = AIR_DATE_RE.sub("", cleaned).strip()
        if cleaned:
            items.append({"day": current_day, "name": cleaned})

    return items, ignored, current_day, ""


def generate_anime_commands(full_id, name):
    parts = name.strip().split()
    if len(parts) > 1:
        first_field = parts[-1]
    else:
        first_field = name.strip()
    
    return [
        f"/add_channel {full_id} F",
        f"/add_anime {first_field}, {name}, {full_id}",
    ]


def is_unfinished(item):
    return item["status"] != "done"


def format_report(state):
    """Build the report from what actually happened to each item."""
    items = state["items"]
    lines = []
    last_day = object()

    if state.get("mode", "makechannel") == "addadmin":
        reported = [i for i in items if i["status"] != "pending"]
    else:
        # A channel that exists is always listed, even if a later step failed,
        # so its invite link is never lost.
        reported = [i for i in items if i.get("channel_id")]

    for item in reported:
        if item["day"] != last_day:
            if lines:
                lines.append("")
            if item["day"]:
                lines.append(f"🔗 {item['day']}")
                lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
            last_day = item["day"]

        lines.append(f"• {item['name']}")
        if item.get("bot_link"):
            lines.append(f"Bot link: {item['bot_link']}")
        for cmd in item.get("commands", []):
            # Only needed by hand if the link bot didn't give a link.
            if item.get("bot_link") and cmd.startswith("/add_channel"):
                continue
            lines.append(cmd)
        if item.get("invite_link"):
            lines.append(f"Invite: {item['invite_link']}")
        if item.get("admins"):
            lines.append(f"🛡 Admins: {', '.join(item['admins'])}")
        if item.get("pfp"):
            lines.append(f"🖼 Pfp: {item['pfp']}")
        for error in item.get("errors", []):
            lines.append(f"⚠️ {error}")
        lines.append("")

    not_created = [i for i in items if i["status"] == "failed" and i not in reported]
    if not_created:
        lines.append("❌ Channels NOT created:")
        for item in not_created:
            lines.append(f"• {item['name']}: {'; '.join(item.get('errors', []))}")
        lines.append("")

    done = sum(1 for i in items if i["status"] == "done")
    failed = sum(1 for i in items if i["status"] == "failed")
    pending = len(items) - done - failed
    lines.append(f"✅ Completed: {done}/{len(items)}")
    if failed:
        lines.append(f"⚠️ With problems: {failed}")
    if pending:
        lines.append(f"⏳ Not started or interrupted: {pending}")
    if state.get("mode", "makechannel") == "makechannel":
        cards = sum(1 for i in items if i.get("card_posted"))
        stickers = sum(1 for i in items if i.get("sticker_posted"))
        pfps = sum(1 for i in items if i.get("pfp"))
        lines.append(f"📤 Info cards posted: {cards}, stickers posted: {stickers}")
        lines.append(f"🖼 Pfps set: {pfps}")
        for folder in dict.fromkeys(i["folder"] for i in items if i.get("folder")):
            count = sum(1 for i in items if i.get("folder") == folder)
            lines.append(f"📁 Added to folder '{folder}': {count}")

    return "\n".join(lines).strip()


# ---------------------------------------------------------------------------
# Core channel creation & admin promotion
# ---------------------------------------------------------------------------

async def create_one_channel(name, is_private):
    logger.info(f"Creating channel: '{name}' (Private={is_private})")
    result = await client(CreateChannelRequest(
        title=name,
        about="",
        megagroup=False,
    ))
    return result.chats[0]


async def promote_admins_to_channel(channel_entity, admin_usernames, promoted):
    """Add admins, appending each success to `promoted`. Returns error texts."""
    errors = []
    admin_rights = ChatAdminRights(
        change_info=True,
        post_messages=True,
        edit_messages=True,
        delete_messages=True,
        ban_users=True,
        invite_users=True,
        pin_messages=True,
        add_admins=True,
        manage_call=True,
        other=True
    )

    input_channel = await client.get_input_entity(channel_entity)

    for username in admin_usernames:
        if username in promoted:
            continue
        try:
            logger.info(f"Adding admin {username} to channel...")
            user_entity = await client.get_entity(username)
            try:
                await client(InviteToChannelRequest(
                    channel=input_channel,
                    users=[user_entity]
                ))
            except FloodWaitError:
                raise
            except Exception:
                pass

            input_user = await client.get_input_entity(user_entity)

            await client(EditAdminRequest(
                channel=input_channel,
                user_id=input_user,
                admin_rights=admin_rights,
                rank="Admin"
            ))
            promoted.append(username)
            await asyncio.sleep(2)
        except FloodWaitError:
            raise
        except Exception as e:
            logger.error(f"Failed to add {username} as admin: {e}")
            errors.append(f"Admin {username} not added: {e}")
    return errors


# ---------------------------------------------------------------------------
# Automated Search & Forward Sequence
# ---------------------------------------------------------------------------

# The search group can be busy and the search bot slow, so look through many
# messages, wait up to a minute, and only trust messages that are really ours.
SEARCH_POLLS = 40
SEARCH_POLL_SECONDS = 1.5
NOT_A_RESULT = ("cancel", "back", "close", "delete", "next", "prev")


def mentions_title(text, title):
    """True if `text` contains the title, or the start of a long one."""
    wanted = _plain(title)[:40].strip()
    return bool(wanted) and f" {wanted}" in f" {_plain(text or '')}"


def pick_result_button(message, anime_name):
    """The button for this anime, else the first real result, else None."""
    buttons = [
        b for row in getattr(message.reply_markup, "rows", None) or [] for b in row.buttons
        if _plain(b.text) and not any(word in _plain(b.text).split() for word in NOT_A_RESULT)
    ]
    wanted = _plain(anime_name)
    for button in buttons:
        shown = _plain(button.text)
        # Long titles are cut off on buttons.
        if wanted in shown or (len(shown) >= 15 and wanted.startswith(shown)):
            return button
    return buttons[0] if buttons else None


async def find_search_result(group, sent_msg, anime_name):
    for _ in range(SEARCH_POLLS):
        await asyncio.sleep(SEARCH_POLL_SECONDS)
        messages = await client.get_messages(group, limit=100, min_id=sent_msg.id)
        for msg in reversed(messages):
            if msg.out or not getattr(msg.reply_markup, "rows", None):
                continue
            if msg.reply_to_msg_id == sent_msg.id or mentions_title(msg.raw_text, anime_name):
                return msg
    return None


async def find_info_card(group, result_msg, anime_name, button_text):
    """The search bot's card: its own picture message, posted after the click
    or put into the results message itself."""
    unsure = []
    for _ in range(SEARCH_POLLS):
        await asyncio.sleep(SEARCH_POLL_SECONDS)
        messages = await client.get_messages(group, limit=100, min_id=result_msg.id - 1)
        cards = [m for m in reversed(messages) if m.sender_id == result_msg.sender_id and m.photo]
        for msg in cards:
            if mentions_title(msg.raw_text, anime_name) or mentions_title(msg.raw_text, button_text):
                return msg
        unsure = cards
    # The card may use another name for the anime. Accept it only if there is
    # no other card it could be confused with.
    return unsure[0] if len(unsure) == 1 else None


async def post_info_card(target_group_entity, anime_name, channel_entity):
    """Search the group and forward the info card. Returns (error text or None, card message id)."""
    try:
        logger.info(f"Automation: Sending search query for '{anime_name}'")
        sent_msg = await client.send_message(target_group_entity, f"/a {anime_name}")

        result_msg = await find_search_result(target_group_entity, sent_msg, anime_name)
        if not result_msg:
            logger.warning(f"Automation: No search result for '{anime_name}'")
            return "Info card not posted: no search result", None

        button = pick_result_button(result_msg, anime_name)
        if not button:
            logger.warning(f"Automation: No result button for '{anime_name}'")
            return "Info card not posted: the search found nothing", None

        logger.info(f"Automation: Clicking '{button.text}' for '{anime_name}'")
        await result_msg.click(text=button.text)

        card = await find_info_card(target_group_entity, result_msg, anime_name, button.text)
        if not card:
            logger.warning(f"Automation: Info card message not found for '{anime_name}'")
            return "Info card not posted: card did not arrive", None

        logger.info(f"Automation: Forwarding info card anonymously for '{anime_name}'")
        # Telegram gives no error if the message was deleted in the meantime.
        if not await client.forward_messages(channel_entity, card, drop_author=True):
            return "Info card not posted: it was deleted before it could be forwarded", None
        return None, card.id

    except FloodWaitError:
        raise
    except Exception as e:
        logger.error(f"Automation sequence failed for {anime_name}: {e}")
        return f"Info card not posted: {e}", None


async def post_sticker(channel_entity, sticker_path):
    """Post the default sticker. Returns an error text or None."""
    try:
        await client.send_file(channel_entity, sticker_path)
        logger.info("Automation: Sent default sticker.")
        return None
    except FloodWaitError:
        raise
    except Exception as e:
        logger.error(f"Failed to send saved sticker: {e}")
        return f"Sticker not posted: {e}"


# ---------------------------------------------------------------------------
# Channel pictures (TMDB poster, or the info card's picture as a fallback)
# ---------------------------------------------------------------------------

# TMDB's own alternative address. Some internet providers block the usual
# api.themoviedb.org.
TMDB_API = "https://api.tmdb.org/3"
TMDB_IMAGES = "https://image.tmdb.org/t/p/w780"
TMDB_ANIMATION_GENRE = 16

SEASON_RE = re.compile(
    r"[\s,:–-]*(?:\b(?:(?:season|part|cour)\s*\d+|\d+(?:st|nd|rd|th)\s+season"
    r"|final\s+season|s\d{1,2}|\d{1,2})|\(special\))\s*$",
    re.IGNORECASE,
)


def _http_get(url, headers=None):
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.read()


def _tmdb_search(query):
    params = {"query": query, "language": "en-US"}
    headers = {"Accept": "application/json"}
    if TMDB_API_KEY.startswith("eyJ"):  # long "read access token"
        headers["Authorization"] = f"Bearer {TMDB_API_KEY}"
    else:  # short API key
        params["api_key"] = TMDB_API_KEY
    url = f"{TMDB_API}/search/tv?{urllib.parse.urlencode(params)}"
    return json.loads(_http_get(url, headers)).get("results", [])


def _plain(title):
    return re.sub(r"[\W_]+", " ", title.casefold()).strip()


def strip_season(name):
    """'One Punch Man Season 3 Part 2' -> 'One Punch Man'"""
    while True:
        shorter = SEASON_RE.sub("", name).strip()
        if not shorter or shorter == name:
            return name
        name = shorter


def pick_tmdb_match(results, wanted):
    """Best Asian animated result whose title really resembles `wanted`."""
    best, best_score = None, 0.0
    target = _plain(wanted)
    before_colon = _plain(wanted.split(":")[0]) if ":" in wanted else ""
    for result in results:
        if TMDB_ANIMATION_GENRE not in result.get("genre_ids", []):
            continue
        if result.get("original_language") not in ("ja", "ko", "zh"):
            continue
        if not result.get("poster_path"):
            continue
        for title in (result.get("name") or "", result.get("original_name") or ""):
            score = difflib.SequenceMatcher(None, target, _plain(title)).ratio()
            # "MASHLE: MAGIC AND MUSCLES <arc name>" is still that show, but
            # "Red Riding Hood" is not "Red Riding Hood: A Detective Story".
            if (
                len(_plain(title).split()) >= 3
                and target.startswith(_plain(title) + " ")
                and _plain(title) != before_colon
            ):
                score = max(score, 0.9)
            if score > best_score:
                best, best_score = result, score
    return best if best_score >= 0.75 else None


def fetch_tmdb_poster(name):
    """Return (image bytes, matched title), or None. Blocking."""
    base = strip_season(name)
    queries = [name]
    if base != name:
        queries.append(base)
    if ":" in base:
        queries.append(base.split(":")[0].strip())

    for query in queries:
        # Always compare with the full title, so a shortened search can't
        # bring in an unrelated show.
        match = pick_tmdb_match(_tmdb_search(query), name if query == name else base)
        if match:
            return _http_get(TMDB_IMAGES + match["poster_path"]), match["name"]
    return None


def crop_square(image_bytes):
    """Centre-crop to a square JPEG, as Telegram shows channel pictures."""
    with Image.open(io.BytesIO(image_bytes)) as image:
        square = ImageOps.fit(image.convert("RGB"), (640, 640))
    output = io.BytesIO()
    square.save(output, "JPEG", quality=92)
    return output.getvalue()


async def set_channel_photo(channel_entity, image_bytes):
    uploaded = await client.upload_file(crop_square(image_bytes), file_name="pfp.jpg")
    result = await client(EditPhotoRequest(
        channel=channel_entity,
        photo=InputChatUploadedPhoto(file=uploaded),
    ))
    # Remove the "channel photo updated" message this leaves in the channel.
    message_ids = [
        update.message.id for update in getattr(result, "updates", [])
        if isinstance(getattr(update, "message", None), MessageService)
    ]
    if message_ids:
        try:
            await client.delete_messages(channel_entity, message_ids)
        except Exception as e:
            logger.warning(f"Could not delete the photo message: {e}")


async def add_channel_photo(item, target_group_entity, channel_entity):
    """Set the channel picture and note its source. Returns an error text or None."""
    name = item["name"]
    problem = "not found on TMDB"
    try:
        if TMDB_API_KEY:
            try:
                loop = asyncio.get_running_loop()
                found = await loop.run_in_executor(None, fetch_tmdb_poster, name)
                if found:
                    await set_channel_photo(channel_entity, found[0])
                    item["pfp"] = f"TMDB ({found[1]})"
                    return None
            except (OSError, ValueError) as e:
                problem = f"TMDB failed: {e}"
                logger.warning(f"TMDB failed for '{name}': {e}")
        else:
            problem = "TMDB_API_KEY is not set"

        if target_group_entity and item.get("card_msg_id"):
            card = await client.get_messages(target_group_entity, ids=item["card_msg_id"])
            if card and card.photo:
                await set_channel_photo(channel_entity, await client.download_media(card, file=bytes))
                item["pfp"] = "info card"
                return None
            problem += ", info card has no picture"
        return f"Pfp not set: {problem}"

    except FloodWaitError:
        raise
    except Exception as e:
        logger.error(f"Could not set the picture for '{name}': {e}")
        return f"Pfp not set: {e}"


# ---------------------------------------------------------------------------
# Link bot
# ---------------------------------------------------------------------------

LINK_RE = re.compile(r"(?:https?://|\bt\.me/)[^\s<>\"'`]+", re.IGNORECASE)


def bare_username(name):
    return re.sub(r"^(?:https?://)?(?:t\.me/)?@?", "", name.strip(), flags=re.IGNORECASE).casefold()


def extract_links(message):
    """All links in a message: in the text, behind text, or on buttons."""
    links = [m.rstrip(".,;:!)]}") for m in LINK_RE.findall(message.raw_text or "")]
    links += [e.url for e in message.entities or [] if getattr(e, "url", None)]
    for row in getattr(message.reply_markup, "rows", None) or []:
        links += [b.url for b in row.buttons if getattr(b, "url", None)]
    return list(dict.fromkeys(links))


async def request_bot_link(link_bot, full_id):
    """Send /add_channel to the link bot's PM. Returns (error text or None, link)."""
    try:
        sent = await client.send_message(link_bot, f"/add_channel {full_id} F")
        reply_text = ""
        # The bot may first answer "please wait", so keep looking for a link.
        for _ in range(20):
            await asyncio.sleep(1.5)
            for msg in await client.get_messages(link_bot, limit=5):
                if msg.id <= sent.id or msg.out:
                    continue
                reply_text = msg.raw_text or reply_text
                links = extract_links(msg)
                if links:
                    # Prefer links to the bot itself over e.g. a support channel.
                    own = [
                        link for link in links
                        if re.split(r"[/?]", bare_username(link))[0] == bare_username(link_bot)
                    ]
                    return None, " ".join(own or links)
        if reply_text:
            return f"No bot link, {link_bot} replied: {reply_text[:200]}", None
        return f"No bot link: {link_bot} did not reply", None
    except FloodWaitError:
        raise
    except Exception as e:
        logger.error(f"Could not get a link from {link_bot}: {e}")
        return f"No bot link: {e}", None


# ---------------------------------------------------------------------------
# Telegram folder
# ---------------------------------------------------------------------------

def folder_title(folder):
    return getattr(folder.title, "text", folder.title)


async def get_folders():
    result = await client(GetDialogFiltersRequest())
    return [
        f for f in getattr(result, "filters", result)
        if isinstance(f, (DialogFilter, DialogFilterChatlist))
    ]


def find_folder(folders, name):
    wanted = name.strip().casefold()
    return next((f for f in folders if folder_title(f).strip().casefold() == wanted), None)


async def add_channel_to_folder(folder_name, channel_entity):
    """Returns (error text or None, whether the folder is full)."""
    try:
        # Read it fresh each time, so changes you make meanwhile are kept.
        folder = find_folder(await get_folders(), folder_name)
        if not folder:
            return f"Not in folder: '{folder_name}' was not found", False

        peers = list(folder.pinned_peers) + list(folder.include_peers)
        if any(getattr(p, "channel_id", None) == channel_entity.channel_id for p in peers):
            return None, False

        me = await client.get_me()
        limit = 200 if getattr(me, "premium", False) else 100
        if len(peers) >= limit:
            return f"Not in folder: '{folder_name}' is full ({limit} chats)", True

        folder.include_peers.append(channel_entity)
        await client(UpdateDialogFilterRequest(id=folder.id, filter=folder))
        return None, False
    except FloodWaitError:
        raise
    except Exception as e:
        logger.error(f"Could not add the channel to folder '{folder_name}': {e}")
        return f"Not in folder: {e}", False


# ---------------------------------------------------------------------------
# Batch processing loop
# ---------------------------------------------------------------------------

# Only one batch loop may run at a time. The state file alone can't tell us
# that, because it also says "active" after a crash or during the setup steps.
batch_running = False
running_state = None
cancel_event = None


async def pause(seconds):
    """Sleep, waking early if /cancel is sent. Returns True if cancelled."""
    try:
        await asyncio.wait_for(cancel_event.wait(), timeout=seconds)
        return True
    except asyncio.TimeoutError:
        return False


async def process_makechannel_item(event, item, state, target_group_entity):
    """Run the steps this item still needs, saving after each one, so a retry
    continues where it stopped and never creates the same channel twice."""
    name = item["name"]

    if not item.get("channel_id"):
        channel = await create_one_channel(name, state["visibility"] == "private")
        full_id = int(f"-100{channel.id}")
        item["channel_id"] = full_id
        item["access_hash"] = channel.access_hash
        item["commands"] = generate_anime_commands(full_id, name)
        save_state(state)

    raw_id = int(str(item["channel_id"])[len("-100"):])
    channel_entity = InputPeerChannel(raw_id, item["access_hash"])

    if not item.get("invite_link"):
        invite = await client(ExportChatInviteRequest(peer=channel_entity))
        item["invite_link"] = invite.link
        save_state(state)

    if state.get("admin_usernames"):
        item["errors"] += await promote_admins_to_channel(
            channel_entity, state["admin_usernames"], item.setdefault("admins", [])
        )
        save_state(state)

    link_bot = state.get("link_bot")
    if link_bot and not item.get("bot_link"):
        if link_bot in item.get("admins", []):
            error, item["bot_link"] = await request_bot_link(link_bot, item["channel_id"])
        else:
            error = f"No bot link: {link_bot} is not an admin yet"
        if error:
            item["errors"].append(error)
        save_state(state)

    if state.get("folder") and not item.get("folder"):
        folder_name = state["folder"]
        error, is_full = await add_channel_to_folder(folder_name, channel_entity)
        if error:
            item["errors"].append(error)
        else:
            item["folder"] = folder_name
        save_state(state)
        if is_full and state.get("folder_full_notice") != folder_name:
            state["folder_full_notice"] = folder_name
            save_state(state)
            await event.respond(
                f"📁 Folder '{folder_name}' is full. I'll keep creating channels.\n"
                f"Make a new folder and send `/setfolder <name>`. When the batch ends, "
                f"/resume adds the channels that missed out."
            )

    if target_group_entity:
        await post_card_and_sticker(item, state, target_group_entity, channel_entity)

    if (TMDB_API_KEY or target_group_entity) and not item.get("pfp"):
        error = await add_channel_photo(item, target_group_entity, channel_entity)
        if error:
            item["errors"].append(error)
        save_state(state)


async def post_card_and_sticker(item, state, target_group_entity, channel_entity):
    if not item.get("card_posted"):
        error, card_id = await post_info_card(target_group_entity, item["name"], channel_entity)
        if error:
            item["errors"].append(error)
            return
        item["card_posted"] = True
        item["card_msg_id"] = card_id
        save_state(state)
        await asyncio.sleep(2)

    saved_sticker = load_saved_sticker()
    if saved_sticker and not item.get("sticker_posted"):
        error = await post_sticker(channel_entity, saved_sticker)
        if error:
            item["errors"].append(error)
            return
        item["sticker_posted"] = True
        save_state(state)


async def process_addadmin_item(item, state):
    channel_entity = await client.get_entity(item["name"])
    item["errors"] += await promote_admins_to_channel(
        channel_entity, state["admin_usernames"], item.setdefault("admins", [])
    )


async def finish_cancelled(event, state):
    state["active"] = False
    state["cancelled"] = True
    save_state(state)
    logger.info("Batch cancelled.")
    await event.respond("🛑 Batch stopped. Send /report to see what was done, or /resume to continue it later.")


async def process_batch(event, state, start_message):
    global batch_running, running_state, cancel_event
    if batch_running:
        await event.respond("A batch is already running. Send /status or /cancel.")
        return

    # Set before the first await, so a second /resume can't slip in.
    batch_running = True
    running_state = state
    cancel_event = asyncio.Event()
    try:
        state["active"] = True
        state["cancelled"] = False
        save_state(state)
        await event.respond(start_message)
        await run_batch(event, state)
    finally:
        batch_running = False
        running_state = None


async def run_batch(event, state):
    items = state["items"]
    mode = state.get("mode", "makechannel")
    created_since_cooldown = state.get("created_count_since_cooldown", 0)

    target_group_entity = None
    if mode == "makechannel" and TARGET_GROUP:
        try:
            entity_id = int(TARGET_GROUP) if TARGET_GROUP.lstrip("-").isdigit() else TARGET_GROUP
            target_group_entity = await client.get_entity(entity_id)
        except Exception as e:
            logger.error(f"Could not resolve target group '{TARGET_GROUP}': {e}")
            await event.respond(f"❌ Could not resolve target search group '{TARGET_GROUP}': {e}")
            return

    for item in items:
        if not is_unfinished(item):
            continue
        if cancel_event.is_set():
            await finish_cancelled(event, state)
            return

        name = item["name"]
        item["errors"] = []
        try:
            if mode == "makechannel":
                await process_makechannel_item(event, item, state, target_group_entity)
            elif mode == "addadmin":
                await process_addadmin_item(item, state)
            item["status"] = "failed" if item["errors"] else "done"

        except FloodWaitError as e:
            wait_seconds = e.seconds
            logger.warning(f"FloodWait hit! Sleeping for {wait_seconds} seconds.")
            item["status"] = "pending"
            save_state(state)
            await event.respond(
                f"⚠️ Telegram Flood Wait hit. Pausing for {wait_seconds}s "
                f"(~{wait_seconds // 60} min). I'll tell you when to send /resume."
            )
            if await pause(wait_seconds):
                await finish_cancelled(event, state)
                return
            await event.respond("✅ Flood wait cleared. Send /resume to continue.")
            return

        except Exception as e:
            logger.error(f"Error processing '{name}': {e}")
            item["status"] = "failed"
            item["errors"].append(str(e) or type(e).__name__)

        # Failed items are paced too, so errors never cause rapid requests.
        created_since_cooldown += 1
        state["created_count_since_cooldown"] = created_since_cooldown
        save_state(state)

        if created_since_cooldown >= COOLDOWN_EVERY:
            cooldown = random.uniform(COOLDOWN_MIN, COOLDOWN_MAX)
            created_since_cooldown = 0
            state["created_count_since_cooldown"] = 0
            save_state(state)
            logger.info(f"Taking a cooldown break for {int(cooldown // 60)} minutes...")
            await event.respond(
                f"⏸ Taking a safe cooldown break (~{int(cooldown // 60)} min) "
                f"to prevent flood limits..."
            )
            await pause(cooldown)
        else:
            delay = random.uniform(MIN_DELAY, MAX_DELAY)
            logger.info(f"Waiting {int(delay)}s before next channel...")
            await pause(delay)

    # The state file is kept, so /report and /resume still work afterwards.
    # The next /makechannel or /addadmin replaces it.
    state["active"] = False
    save_state(state)

    failed = sum(1 for i in items if is_unfinished(i))
    logger.info(f"Batch processing complete! {failed} item(s) with problems.")
    if failed:
        await event.respond(
            f"⚠️ **Batch finished, but {failed} of {len(items)} item(s) had problems.**\n"
            f"Send /resume to retry only what's missing."
        )
    else:
        await event.respond("🎉 **Batch processing complete!**")
    # No markdown here: it would break links that contain underscores.
    await send_long_message(event, format_report(state), parse_mode=None)


# ---------------------------------------------------------------------------
# Command Handlers & Wizard
# ---------------------------------------------------------------------------

def is_owner(event):
    return OWNER_ID is not None and event.sender_id == OWNER_ID


@client.on(events.NewMessage(pattern=r"/setsticker$"))
async def setsticker_cmd(event):
    if not is_owner(event):
        return
    
    reply = await event.get_reply_message()
    if not reply or not reply.media:
        await event.respond("❌ Please reply to a **sticker** with `/setsticker` to save it.")
        return

    is_sticker = False
    if hasattr(reply.media, 'document'):
        for attr in reply.media.document.attributes:
            if isinstance(attr, DocumentAttributeSticker):
                is_sticker = True
                break

    if not is_sticker:
        await event.respond("❌ The message you replied to is not a valid sticker.")
        return

    await reply.download_media(file=STICKER_PATH)
    logger.info("Default sticker updated successfully.")
    await event.respond("✅ Default sticker saved successfully!")


@client.on(events.NewMessage(pattern=r"/makechannel$"))
async def makechannel_cmd(event):
    if not is_owner(event):
        return

    existing = load_state()
    if batch_running or (existing and existing.get("active")):
        await event.respond("There's already an active batch. Send /resume or /cancel first.")
        return

    state = {
        "active": True,
        "chat_id": event.chat_id,
        "mode": "makechannel",
        "visibility": None,
        "awaiting_visibility": True,
        "awaiting_admins": False,
        "awaiting_link_bot": False,
        "awaiting_folder": False,
        "awaiting_list": False,
        "link_bot": None,
        "folder": None,
        "admin_usernames": [],
        "items": [],
        "created_count_since_cooldown": 0,
    }
    save_state(state)
    await event.respond("Private or Public? Reply with `private` or `public`.")


@client.on(events.NewMessage(pattern=r"^/addadmin\s+(.+)"))
async def addadmin_command(event):
    if not is_owner(event):
        return

    existing = load_state()
    if batch_running or (existing and existing.get("active")):
        await event.respond("There's already an active batch. Send /resume or /cancel first.")
        return

    raw_args = event.pattern_match.group(1).strip()
    admin_usernames = raw_args.split()

    state = {
        "active": True,
        "chat_id": event.chat_id,
        "mode": "addadmin",
        "awaiting_visibility": False,
        "awaiting_admins": False,
        "awaiting_list": True,
        "admin_usernames": admin_usernames,
        "items": [],
        "created_count_since_cooldown": 0,
    }
    save_state(state)
    await event.respond(f"✅ Admins recorded: {', '.join(admin_usernames)}\n\nNow send your channel list.")


@client.on(events.NewMessage(pattern=r"(?i)^(private|public)$"))
async def visibility_reply(event):
    if not is_owner(event):
        return
    state = load_state()
    if not state or not state.get("active") or not state.get("awaiting_visibility"):
        return
    if state.get("chat_id") != event.chat_id:
        return

    state["visibility"] = event.raw_text.strip().lower()
    state["awaiting_visibility"] = False
    state["awaiting_admins"] = True
    save_state(state)

    await event.respond("Got it! Which bots/usernames should be added as admins? (Or type `none`)")


FOLDER_QUESTION = (
    "✅ Which Telegram folder should the channels go in? "
    "Send its name (or type `none`)."
)


async def check_folder(name):
    """Returns (the folder's exact name, None) or (None, what is wrong)."""
    try:
        folders = await get_folders()
    except Exception as e:
        return None, f"❌ Could not read your folders: {e}"
    folder = find_folder(folders, name)
    if folder:
        return folder_title(folder), None
    names = ", ".join(folder_title(f) for f in folders) or "none yet"
    return None, (
        f"❌ No folder called '{name}'. Your folders: {names}.\n"
        f"Create it in Telegram with at least one chat in it."
    )


def format_preview(items, ignored, duplicates, open_title=""):
    lines = [f"📋 **{len(items)} channel(s) to create or update:**"]
    last_day = None
    for number, item in enumerate(items, 1):
        if item["day"] != last_day:
            last_day = item["day"]
            lines += ["", f"🔗 {last_day}"]
        lines.append(f"{number}. {item['name']}")
    if ignored:
        lines += ["", "Ignored as headings: " + " | ".join(ignored)]
    if duplicates:
        lines += ["", "Skipped duplicates: " + " | ".join(duplicates)]
    if open_title:
        lines += ["", f"⚠️ This title is cut off, so it isn't counted yet: {open_title}\nSend the rest of the list."]
    lines += ["", "Send `start` to begin, send more titles to add them, or /cancel."]
    return "\n".join(lines)


@client.on(events.NewMessage(pattern=r"^/setfolder\s+(.+)"))
async def setfolder_cmd(event):
    if not is_owner(event):
        return
    folder, problem = await check_folder(event.pattern_match.group(1))
    if problem:
        await event.respond(problem)
        return
    # While a batch runs, its loop holds the current state in memory.
    state = running_state or load_state()
    if not state or state.get("mode") != "makechannel" or (state.get("cancelled") and not state["items"]):
        await event.respond("No channel batch to change.")
        return
    state["folder"] = folder
    save_state(state)
    await event.respond(f"✅ New channels will go in '{folder}'.")


@client.on(events.NewMessage())
async def wizard_responses(event):
    if not is_owner(event):
        return
    if event.raw_text.strip().startswith("/"):
        return
    if event.raw_text.strip().lower() in ("private", "public"):
        return

    state = load_state()
    if not state or not state.get("active"):
        return
    # Only listen in the chat where the batch was started.
    if state.get("chat_id") != event.chat_id:
        return

    if state.get("awaiting_admins"):
        text = event.raw_text.strip()
        if text.lower() == "none":
            state["admin_usernames"] = []
        else:
            state["admin_usernames"] = text.split()

        state["awaiting_admins"] = False
        if state["admin_usernames"]:
            state["awaiting_link_bot"] = True
            save_state(state)
            await event.respond(
                f"✅ Admins saved: {', '.join(state['admin_usernames'])}\n"
                f"Which one is the link bot? Send its username (or type `none`)."
            )
        else:
            state["awaiting_folder"] = True
            save_state(state)
            await event.respond(FOLDER_QUESTION)
        return

    if state.get("awaiting_link_bot"):
        text = event.raw_text.strip()
        if text.lower() != "none":
            admins = state["admin_usernames"]
            match = next((a for a in admins if bare_username(a) == bare_username(text)), None)
            if not match:
                await event.respond(
                    f"❌ The link bot must be one of the admins: {', '.join(admins)}.\n"
                    f"Send one of those, or `none`."
                )
                return
            state["link_bot"] = match
        state["awaiting_link_bot"] = False
        state["awaiting_folder"] = True
        save_state(state)
        await event.respond(FOLDER_QUESTION)
        return

    if state.get("awaiting_folder"):
        text = event.raw_text.strip()
        if text.lower() != "none":
            folder, problem = await check_folder(text)
            if problem:
                await event.respond(f"{problem}\nSend another name, or `none`.")
                return
            state["folder"] = folder
        state["awaiting_folder"] = False
        state["awaiting_list"] = True
        save_state(state)
        await event.respond("✅ Now send or paste your anime list.")
        return

    if state.get("awaiting_list"):
        if event.raw_text.strip().lower() == "start" and state["items"]:
            state["awaiting_list"] = False
            save_state(state)
            await process_batch(
                event, state,
                f"🚀 Starting batch of {len(state['items'])} channel(s) safely with slow pacing. "
                f"I will send the final summary report when complete."
            )
            return

        # Nothing is created until `start`, so a long list can be sent in
        # several messages and mistakes can still be cancelled.
        text = event.raw_text
        if state.get("open_title"):
            text = f"❯ {state['open_title']}\n{text}"
        items, ignored, last_day, open_title = parse_list(text, state.get("last_day"))
        state["open_title"] = open_title
        known = {i["name"].casefold() for i in state["items"]}
        duplicates = []
        for it in items:
            if it["name"].casefold() in known:
                duplicates.append(it["name"])
                continue
            known.add(it["name"].casefold())
            it["status"] = "pending"
            state["items"].append(it)
        state["last_day"] = last_day
        save_state(state)

        if not state["items"] and not open_title:
            await event.respond("No items found. Try again.")
            return
        await send_long_message(event, format_preview(state["items"], ignored, duplicates, open_title))


@client.on(events.NewMessage(pattern=r"/resume$"))
async def resume_cmd(event):
    if not is_owner(event):
        return
    if batch_running:
        await event.respond("The batch is still running or waiting. Send /status or /cancel.")
        return
    state = load_state()
    if not state or (state.get("cancelled") and not state["items"]):
        await event.respond("No batch to resume.")
        return
    if state.get("active") and (state.get("awaiting_list") or not state["items"]):
        await event.respond("This batch hasn't started yet. Finish the setup questions, or send /cancel.")
        return
    remaining = sum(1 for i in state["items"] if is_unfinished(i))
    if not remaining and not state.get("active"):
        await event.respond("No batch to resume.")
        return
    await process_batch(event, state, f"Resuming -- {remaining} item(s) left.")


@client.on(events.NewMessage(pattern=r"/status$"))
async def status_cmd(event):
    if not is_owner(event):
        return
    state = load_state()
    if not state or not state.get("active"):
        await event.respond("No in-progress batch.")
        return
    done = sum(1 for i in state["items"] if i["status"] == "done")
    failed = sum(1 for i in state["items"] if i["status"] == "failed")
    total = len(state["items"])
    text = f"Progress: {done}/{total} completed."
    if failed:
        text += f" {failed} with problems."
    await event.respond(text)


@client.on(events.NewMessage(pattern=r"/report$"))
async def report_cmd(event):
    if not is_owner(event):
        return
    state = load_state()
    if not state or not state.get("items"):
        await event.respond("❌ No batch report found in state.")
        return
    
    await event.respond("📋 **Retrieved Batch Report:**")
    # No markdown here: it would break links that contain underscores.
    await send_long_message(event, format_report(state), parse_mode=None)


@client.on(events.NewMessage(pattern=r"/cancel$"))
async def cancel_cmd(event):
    if not is_owner(event):
        return
    if batch_running:
        # The running loop owns the state file, so let it stop itself.
        cancel_event.set()
        await event.respond("Stopping. If a channel is being set up right now, I'll finish that one first.")
        return
    state = load_state()
    if not state or not state.get("active"):
        await event.respond("Nothing to cancel.")
        return
    started = any(i["status"] != "pending" or i.get("channel_id") for i in state["items"])
    if not started:
        state["items"] = []  # nothing was created, so there is nothing to resume
    state["active"] = False
    state["cancelled"] = True
    save_state(state)
    await event.respond("Batch cancelled." + (" Send /resume to continue it later." if started else ""))


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

async def main():
    await client.start()
    me = await client.get_me()
    logger.info(f"Logged in as {me.first_name} (id={me.id})")
    if OWNER_ID is None:
        logger.warning(f"OWNER_ID is not set. Your user ID is {me.id}")
    logger.info("Is ready.")
    await client.run_until_disconnected()


if __name__ == "__main__":
    with client:
        client.loop.run_until_complete(main())
